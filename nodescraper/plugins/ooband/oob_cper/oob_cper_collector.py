###############################################################################
#
# MIT License
#
# Copyright (c) 2026 Advanced Micro Devices, Inc.
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
#
###############################################################################
"""Copy CPER files from the BMC and from the AMC behind it (same locations as oob_query)."""
from __future__ import annotations

import base64
import binascii
import math
import posixpath
import socket
import time
from typing import Optional, Union

import paramiko

from nodescraper.base import InBandDataCollector
from nodescraper.connection.inband import InBandConnection
from nodescraper.connection.inband.inband import CommandArtifact
from nodescraper.connection.inband.inbandremote import RemoteShell, SSHConnectionError
from nodescraper.connection.inband.sshparams import SSHConnectionParams
from nodescraper.connection.oob_ssh.bmc_relay import (
    ChannelMode,
    exec_relay_failure_detail,
    open_relay_channel,
)
from nodescraper.enums import (
    EventCategory,
    EventPriority,
    ExecutionStatus,
    OSFamily,
    SystemInteractionLevel,
)
from nodescraper.models import TaskResult
from nodescraper.plugins.inband.amdsmi.cper import MAX_EVENT_CPER_FILES
from nodescraper.utils import shell_quote

from .collector_args import (
    DEFAULT_AMC_PASSWORD,
    DTB_SOURCE_NAME,
    CperSourceSpec,
    OobCperCollectorArgs,
)
from .oob_cper_data import CollectedCperFile, CperSourceResult, OobCperDataModel

# DTB (debug trace buffer) CPERs are generated on demand by a firmware script on the AMC.
DTB_CPER_SCRIPT = "/usr/sbin/tbai-dbus-interface-test.sh"
DTB_CPER_DIR = "/var/lib/amd-dts"
DTB_POLL_INTERVAL_SECONDS = 10
DTB_SETTLE_SECONDS = 2
# Exit code of the shell's `test` for a normal negative result.
TEST_FALSE_EXIT_CODE = 1


class OobCperCollector(InBandDataCollector[OobCperDataModel, OobCperCollectorArgs]):
    """Copy CPERs from BMC and AMC directories into cpers/<controller>/<source>/ in the log folder."""

    DATA_MODEL = OobCperDataModel
    SUPPORTED_OS_FAMILY = {OSFamily.LINUX, OSFamily.UNKNOWN}

    DOCUMENTATION_COLLECTION_ITEMS: tuple[str, ...] = (
        "BMC SSH: copy CPER files from /var/lib/amd-bmc-ras (CPU) and /var/lib/pldm-cper (NIC), "
        "falling back to /var/cper for NIC CPERs on older firmware.",
        "AMC SSH tunneled through the BMC: copy CPER files from /var/lib/amd-amc-ras "
        "(PLDM bundle <= 26.11) or /run/initramfs/cper/amd-amc-ras (>= 26.12).",
        "Files are read over one SFTP session per source, with a base64 fallback when SFTP "
        "cannot read a file or is not available.",
        "Optional (collect_dtb_cpers): run tbai-dbus-interface-test.sh SOC_<n>_ALL on the AMC and "
        "copy the DTB CPER it writes to /var/lib/amd-dts.",
    )

    # ---------------------------------------------------------------- remote helpers

    def _run(
        self,
        shell: InBandConnection,
        controller: str,
        command: str,
        *,
        sudo: bool,
        timeout: int,
        log_artifact: bool = True,
    ) -> CommandArtifact:
        res = shell.run_command(command=command, sudo=sudo, timeout=timeout)
        if log_artifact:
            self.result.artifacts.append(
                res.model_copy(update={"command": f"[{controller}] {res.command}"})
            )
        return res

    def _sftp_known_unavailable(self, shell: InBandConnection) -> bool:
        return id(shell) in getattr(self, "_no_sftp_shells", set())

    def _mark_sftp_unavailable(self, shell: InBandConnection) -> None:
        """Remember that this connection has no SFTP, so later reads go straight to base64."""
        if not hasattr(self, "_no_sftp_shells"):
            self._no_sftp_shells: set[int] = set()
        self._no_sftp_shells.add(id(shell))

    @staticmethod
    def _probe_failed(probe: CommandArtifact) -> bool:
        """True when a `test` probe did not give a clean yes/no answer.

        `test` exits 0 or 1 and prints nothing. Any other exit code (124 for an SSH failure or
        timeout), or exit 1 with stderr output (for example sudo refusing the command), means the
        check itself did not run.
        """
        if probe.exit_code not in (0, TEST_FALSE_EXIT_CODE):
            return True
        return probe.exit_code == TEST_FALSE_EXIT_CODE and bool((probe.stderr or "").strip())

    def _read_base64(
        self,
        shell: InBandConnection,
        controller: str,
        remote_path: str,
        *,
        sudo: bool,
        timeout: int,
        sftp_error: Optional[Exception] = None,
    ) -> bytes:
        """Read a remote file by running base64 on it over the shell."""
        res = self._run(
            shell,
            controller,
            f"base64 {shell_quote(remote_path)}",
            sudo=sudo,
            timeout=timeout,
            log_artifact=False,
        )
        if res.exit_code != 0:
            detail = (res.stderr or "").strip() or f"exit code {res.exit_code}"
            raise IOError(f"SFTP read failed ({sftp_error}); base64 fallback failed ({detail})")
        try:
            return base64.b64decode("".join(res.stdout.split()), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise IOError(f"base64 fallback returned invalid data: {exc}") from exc

    def _read_bytes(
        self,
        shell: InBandConnection,
        controller: str,
        remote_path: str,
        *,
        sudo: bool,
        timeout: int,
    ) -> bytes:
        """Read one remote file over SFTP, falling back to base64 over the shell."""
        sftp_error: Optional[Exception] = None
        if not self._sftp_known_unavailable(shell):
            try:
                # encoding=None reads binary; RemoteShell supports it though the base class types str.
                artifact = shell.read_file(
                    filename=remote_path, encoding=None, strip=False  # type: ignore[arg-type]
                )
                contents = getattr(artifact, "contents", b"")
                if isinstance(contents, bytes):
                    return contents
            except Exception as exc:  # noqa: BLE001 - fall back to base64 below
                sftp_error = exc
        return self._read_base64(
            shell, controller, remote_path, sudo=sudo, timeout=timeout, sftp_error=sftp_error
        )

    def _read_many(
        self,
        shell: InBandConnection,
        controller: str,
        remote_paths: list[str],
        *,
        sudo: bool,
        timeout: int,
    ) -> list[Union[bytes, Exception]]:
        """Read several files, returning the contents or the failure for each one.

        All files go through a single SFTP session when the connection supports it. A file
        that SFTP cannot read is retried with base64, and when the SFTP subsystem is not
        available at all that is remembered so it is not attempted again on this connection.
        """
        sftp_results: Optional[list[Union[bytes, Exception]]] = None
        session_error: Optional[Exception] = None
        batch_reader = getattr(shell, "read_files_with_errors", None)
        if batch_reader is None:
            # Connection types without batch reads keep the per-file SFTP/base64 behaviour.
            results: list[Union[bytes, Exception]] = []
            for remote_path in remote_paths:
                try:
                    results.append(
                        self._read_bytes(shell, controller, remote_path, sudo=sudo, timeout=timeout)
                    )
                except Exception as exc:  # noqa: BLE001
                    results.append(exc)
            return results

        if remote_paths and not self._sftp_known_unavailable(shell):
            try:
                sftp_results = batch_reader(remote_paths, timeout=timeout)
            except Exception as exc:  # noqa: BLE001 - the SFTP session could not be opened
                session_error = exc
                self._mark_sftp_unavailable(shell)
                self.logger.info(
                    "SFTP is not available on the %s (%s); reading files with base64",
                    controller,
                    exc,
                )

        if sftp_results is not None and any(
            isinstance(item, (socket.timeout, TimeoutError)) for item in sftp_results
        ):
            self._mark_sftp_unavailable(shell)
            self.logger.info(
                "SFTP on the %s stopped responding; reading the remaining files with base64",
                controller,
            )

        results = []
        for index, remote_path in enumerate(remote_paths):
            item = sftp_results[index] if sftp_results is not None else session_error
            if isinstance(item, bytes):
                results.append(item)
                continue
            try:
                results.append(
                    self._read_base64(
                        shell, controller, remote_path, sudo=sudo, timeout=timeout, sftp_error=item
                    )
                )
            except Exception as exc:  # noqa: BLE001
                results.append(exc)
        return results

    def _collect_source(
        self,
        shell: InBandConnection,
        source: CperSourceSpec,
        args: OobCperCollectorArgs,
        data: OobCperDataModel,
        *,
        sudo: bool,
    ) -> CperSourceResult:
        """Collect one source from its main path, falling back to older paths in order.

        A path that is missing or holds no files to collect moves on to the next path. The
        first path that yields files, or that fails, decides the result, so a failure is never
        hidden by a fallback. Never raises; failures are recorded on the result.
        """
        tried: list[str] = []
        first_empty: Optional[CperSourceResult] = None
        for index, path in enumerate(source.search_paths):
            tried.append(path)
            attempt = self._collect_path(shell, source, path, args, data, sudo=sudo)
            if attempt.status in ("collected", "error"):
                if index > 0 and attempt.status == "collected":
                    self._log_event(
                        category=EventCategory.RUNTIME,
                        description=(
                            f"{source.controller} {source.name} collected from fallback path {path}"
                        ),
                        data={"source": source.name, "path": path, "paths_tried": list(tried)},
                        priority=EventPriority.INFO,
                    )
                attempt.paths_tried = tried
                return attempt
            if attempt.status == "empty" and first_empty is None:
                first_empty = attempt
        # No path yielded files: report the first one that exists but was empty, otherwise the
        # main path as missing.
        result = first_empty or CperSourceResult(
            name=source.name, controller=source.controller, path=source.path, status="missing"
        )
        result.paths_tried = tried
        return result

    def _collect_path(
        self,
        shell: InBandConnection,
        source: CperSourceSpec,
        path: str,
        args: OobCperCollectorArgs,
        data: OobCperDataModel,
        *,
        sudo: bool,
    ) -> CperSourceResult:
        """Copy one directory for a source. Never raises; failures are recorded on the result."""
        ctrl = source.controller
        result = CperSourceResult(name=source.name, controller=ctrl, path=path, status="collected")
        root = path.rstrip("/") or "/"

        exists = self._run(
            shell, ctrl, f"test -d {shell_quote(root)}", sudo=sudo, timeout=args.timeout
        )
        # A probe that did not give a clean yes/no answer is an error, not a missing directory.
        if self._probe_failed(exists):
            result.status = "error"
            result.error = (exists.stderr or "").strip() or f"test exit code {exists.exit_code}"
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"Could not check {ctrl} CPER directory {root}",
                data={
                    "source": source.name,
                    "controller": ctrl,
                    "exit_code": exists.exit_code,
                    "error": result.error,
                },
                priority=EventPriority.ERROR,
                console_log=True,
            )
            return result
        if exists.exit_code == TEST_FALSE_EXIT_CODE:
            result.status = "missing"
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"{ctrl} CPER directory not present: {root}",
                data={"source": source.name, "controller": ctrl, "path": root},
                priority=EventPriority.INFO,
            )
            return result

        # The trailing slash makes a symlinked source directory resolve to its target before
        # find walks it; without it find lists the link itself and finds no files. Some BMC
        # firmware links its CPER directories to persistent storage. Links inside the directory
        # are still not followed.
        listing_root = root if root == "/" else f"{root}/"
        listing = self._run(
            shell,
            ctrl,
            f"find {shell_quote(listing_root)} -type f",
            sudo=sudo,
            timeout=args.timeout,
        )
        # A nonzero find exit is always an error, even when it printed some paths: a subtree may
        # have been unreadable or changed during the walk, so the listing can be incomplete.
        listing_error: Optional[str] = None
        if listing.exit_code != 0:
            listing_error = (listing.stderr or "").strip() or f"find exit code {listing.exit_code}"
            partial = bool(listing.stdout.strip())
            self._log_event(
                category=EventCategory.RUNTIME,
                description=(
                    f"Listing of {ctrl} CPER directory {root} is incomplete"
                    if partial
                    else f"Could not list {ctrl} CPER directory {root}"
                ),
                data={
                    "source": source.name,
                    "controller": ctrl,
                    "exit_code": listing.exit_code,
                    "error": listing_error,
                },
                priority=EventPriority.ERROR,
                console_log=True,
            )
            if not partial:
                result.status = "error"
                result.error = listing_error
                return result
            # The files that were listed are still collected below; the source stays an error.

        remote_files = sorted(line.strip() for line in listing.stdout.splitlines() if line.strip())
        if args.cper_files_only:
            remote_files = [p for p in remote_files if p.lower().endswith(".cper")]

        failures: list[str] = []
        read_results = self._read_many(shell, ctrl, remote_files, sudo=sudo, timeout=args.timeout)
        for remote_path, contents in zip(remote_files, read_results, strict=False):
            relative = (
                remote_path[len(root) :].lstrip("/")
                if remote_path.startswith(root)
                else remote_path
            )
            if isinstance(contents, Exception):
                failures.append(f"{remote_path}: {contents}")
                continue
            item = CollectedCperFile(
                controller=ctrl,
                source=source.name,
                remote_path=remote_path,
                relative_path=relative,
                size_bytes=len(contents),
                contents=contents,
            )
            data.files.append(item)
            result.file_count += 1
            if item.is_cper:
                result.cper_count += 1

        if failures:
            result.status = "error"
            result.error = f"{len(failures)} file(s) could not be read"
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"Could not read {len(failures)} file(s) from {ctrl} {root}",
                data={
                    "source": source.name,
                    "controller": ctrl,
                    "failure_count": len(failures),
                    "failures": failures[:MAX_EVENT_CPER_FILES],
                },
                priority=EventPriority.ERROR,
                console_log=True,
            )
        elif result.file_count == 0 and listing_error is None:
            result.status = "empty"

        if listing_error is not None:
            result.status = "error"
            listing_note = f"listing incomplete: {listing_error}"
            result.error = f"{result.error}; {listing_note}" if result.error else listing_note

        if result.file_count:
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"Collected {result.cper_count} CPER file(s) from {ctrl} {root}",
                data={
                    "source": source.name,
                    "controller": ctrl,
                    "path": root,
                    "file_count": result.file_count,
                    "cper_count": result.cper_count,
                },
                priority=EventPriority.INFO,
            )
        return result

    # ---------------------------------------------------------------- DTB CPERs

    def _dtb_snapshot(
        self, shell: InBandConnection, pattern: str, timeout: int
    ) -> Optional[dict[str, tuple[int, int]]]:
        """Return {path: (mtime, size)} for DTB CPER files matching a glob in DTB_CPER_DIR.

        Returns an empty dict when no file matches, and None when the listing failed or is
        incomplete, so callers never mistake a failed listing for an empty directory.
        """
        # The loop exits 0 when nothing matches (the unexpanded glob fails the -e test) and
        # non-zero when stat fails on a file that does exist.
        res = self._run(
            shell,
            "AMC",
            f"for f in {DTB_CPER_DIR}/{pattern}; do "
            '[ -e "$f" ] || continue; stat -c \'%Y %s %n\' "$f" || exit 2; done',
            sudo=False,
            timeout=timeout,
            log_artifact=False,
        )
        if res.exit_code != 0:
            return None
        snapshot: dict[str, tuple[int, int]] = {}
        for line in res.stdout.splitlines():
            if not line.strip():
                continue
            parts = line.split(None, 2)
            if len(parts) != 3 or not parts[0].isdigit() or not parts[1].isdigit():
                return None
            snapshot[parts[2].strip()] = (int(parts[0]), int(parts[1]))
        return snapshot

    def _wait_for_dtb_cper(
        self,
        shell: InBandConnection,
        soc: int,
        before: dict[str, tuple[int, int]],
        args: OobCperCollectorArgs,
    ) -> Optional[str]:
        """Wait for a new or rewritten, non-empty DTB CPER for one SOC. Returns its path."""
        pattern = f"soc_{soc}_all_tracelog*.cper"
        attempts = max(1, math.ceil(args.dtb_poll_timeout / DTB_POLL_INTERVAL_SECONDS))
        for _ in range(attempts):
            time.sleep(DTB_POLL_INTERVAL_SECONDS)
            now = self._dtb_snapshot(shell, pattern, args.timeout)
            if now is None:
                continue  # a failed listing says nothing about what is new
            fresh = sorted(
                path for path, state in now.items() if state[1] > 0 and before.get(path) != state
            )
            if not fresh:
                continue
            # Only accept the file once it has stopped changing, so a partial write is not copied.
            time.sleep(DTB_SETTLE_SECONDS)
            settled = self._dtb_snapshot(shell, pattern, args.timeout)
            if settled is not None and settled.get(fresh[-1]) == now[fresh[-1]]:
                return fresh[-1]
        return None

    def _collect_dtb_cpers(
        self, shell: InBandConnection, args: OobCperCollectorArgs, data: OobCperDataModel
    ) -> CperSourceResult:
        """Generate one DTB CPER per SOC on the AMC and copy it. Never raises."""
        result = CperSourceResult(
            name=DTB_SOURCE_NAME, controller="AMC", path=DTB_CPER_DIR, status="collected"
        )
        present = self._run(
            shell, "AMC", f"test -x {DTB_CPER_SCRIPT}", sudo=False, timeout=args.timeout
        )
        if self._probe_failed(present):
            result.status = "error"
            result.error = (present.stderr or "").strip() or f"test exit code {present.exit_code}"
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"DTB CPERs not collected: could not check for {DTB_CPER_SCRIPT}",
                data={
                    "script": DTB_CPER_SCRIPT,
                    "exit_code": present.exit_code,
                    "error": result.error,
                },
                priority=EventPriority.ERROR,
                console_log=True,
            )
            return result
        if present.exit_code == TEST_FALSE_EXIT_CODE:
            result.status = "missing"
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"DTB CPERs not collected: {DTB_CPER_SCRIPT} is not present on the AMC",
                data={"script": DTB_CPER_SCRIPT},
                priority=EventPriority.WARNING,
                console_log=True,
            )
            return result

        # Files already on the AMC are left alone; only ones that appear or change are collected.
        before = self._dtb_snapshot(shell, "soc_*_all_tracelog*.cper", args.timeout)
        if before is None:
            # Without a reliable baseline an old file could be mistaken for a new one and then
            # deleted, so nothing is generated or cleaned up.
            result.status = "error"
            result.error = f"could not list the existing DTB CPERs in {DTB_CPER_DIR}"
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"DTB CPERs not collected: {result.error}",
                data={"path": DTB_CPER_DIR},
                priority=EventPriority.ERROR,
                console_log=True,
            )
            return result
        failures: list[str] = []
        cleanup_failures: list[str] = []
        for soc in args.dtb_socs:
            self.logger.info("Generating DTB CPER for SOC %d on the AMC", soc)
            self._run(
                shell, "AMC", f"{DTB_CPER_SCRIPT} SOC_{soc}_ALL", sudo=False, timeout=args.timeout
            )
            remote_path = self._wait_for_dtb_cper(shell, soc, before, args)
            if remote_path is None:
                failures.append(f"SOC {soc}: no DTB CPER appeared within {args.dtb_poll_timeout}s")
                continue
            try:
                contents = self._read_bytes(
                    shell, "AMC", remote_path, sudo=False, timeout=args.timeout
                )
            except Exception as exc:  # noqa: BLE001
                failures.append(f"SOC {soc}: {remote_path}: {exc}")
                continue
            data.files.append(
                CollectedCperFile(
                    controller="AMC",
                    source=DTB_SOURCE_NAME,
                    remote_path=remote_path,
                    relative_path=posixpath.basename(remote_path),
                    size_bytes=len(contents),
                    contents=contents,
                )
            )
            result.file_count += 1
            result.cper_count += 1
            if args.dtb_remove_after_collect:
                removed = self._run(
                    shell,
                    "AMC",
                    f"rm -f {shell_quote(remote_path)}",
                    sudo=False,
                    timeout=args.timeout,
                )
                if removed.exit_code != 0:
                    detail = (removed.stderr or "").strip() or f"exit code {removed.exit_code}"
                    cleanup_failures.append(f"{remote_path}: {detail}")

        if cleanup_failures:
            self._log_event(
                category=EventCategory.RUNTIME,
                description=(
                    f"Could not remove {len(cleanup_failures)} collected DTB CPER(s) from the AMC"
                ),
                data={"path": DTB_CPER_DIR, "failures": cleanup_failures},
                priority=EventPriority.WARNING,
                console_log=True,
            )

        if failures:
            result.status = "error"
            result.error = f"{len(failures)} of {len(args.dtb_socs)} SOC(s) produced no DTB CPER"
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"DTB CPERs not collected for {len(failures)} SOC(s)",
                data={
                    "failures": failures,
                    "note": "DTB CPERs need AMC firmware with DTB support and powered GPUs",
                },
                priority=EventPriority.WARNING,
                console_log=True,
            )
        if result.file_count:
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"Collected {result.cper_count} DTB CPER file(s) from the AMC",
                data={"source": DTB_SOURCE_NAME, "path": DTB_CPER_DIR, "socs": args.dtb_socs},
                priority=EventPriority.INFO,
            )
        return result

    # ---------------------------------------------------------------- AMC connection

    def _open_amc_shell(
        self, args: OobCperCollectorArgs
    ) -> tuple[Optional[RemoteShell], Optional[str]]:
        """Open SSH to the AMC through the BMC. Returns (shell, None) or (None, reason)."""
        target = f"{args.amc_host}:{args.amc_port}"
        client = getattr(self.connection, "client", None)
        transport = client.get_transport() if client is not None else None
        if transport is None or not transport.is_active():
            return None, (
                "the SSH session to the BMC is not open, so there is no path to the AMC behind it"
            )

        try:
            # AUTO uses SSH port forwarding, and relays through socat on the BMC when the BMC
            # prohibits forwarding.
            channel, _ = open_relay_channel(
                transport,
                str(args.amc_host),
                args.amc_port,
                mode=ChannelMode.AUTO,
                timeout=args.amc_connect_timeout,
                logger=self.logger,
            )
        except paramiko.ChannelException as exc:
            if exc.code == 2:
                return None, (
                    f"the BMC could not open a TCP connection to the AMC at {target}. The AMC may "
                    "be powered off or rebooting, or the BMC's internal network link to the AMC "
                    "(usually usb0) is down"
                )
            return None, (
                f"the BMC rejected the tunnel to the AMC at {target}: {exc.text} (code {exc.code})"
            )
        except (paramiko.SSHException, OSError, EOFError) as exc:
            return None, f"opening a tunnel through the BMC to the AMC at {target} failed: {exc}"

        shell = RemoteShell(
            SSHConnectionParams(
                hostname=args.amc_host,
                username=args.amc_username,
                password=args.amc_password,
                port=args.amc_port,
            ),
            sock=channel,
            verify_host_key=args.verify_amc_host_key,
        )
        try:
            shell.connect_ssh()
        except Exception as exc:  # noqa: BLE001 - explained below
            reason = self._explain_amc_login_failure(exc, args, target)
            relay_detail = exec_relay_failure_detail(channel)
            shell.client.close()
            channel.close()
            if relay_detail:
                reason = f"{reason} ({relay_detail})"
            return None, reason
        return shell, None

    @staticmethod
    def _explain_amc_login_failure(exc: Exception, args: OobCperCollectorArgs, target: str) -> str:
        # RemoteShell wraps paramiko/socket errors in SSHConnectionError; explain the original.
        if isinstance(exc, SSHConnectionError) and exc.__cause__ is not None:
            exc = exc.__cause__  # type: ignore[assignment]
        if isinstance(exc, paramiko.AuthenticationException):
            which = (
                "the OpenBMC factory default password"
                if args.amc_password.get_secret_value() == DEFAULT_AMC_PASSWORD
                else "the password from collection_args.amc_password"
            )
            return (
                f"the AMC at {target} rejected the SSH login for user '{args.amc_username}' "
                f"using {which}. Set collection_args.amc_username and "
                "collection_args.amc_password to this AMC's SSH credentials"
            )
        if isinstance(exc, paramiko.BadHostKeyException):
            return (
                f"the AMC at {target} presented a host key that does not match known_hosts. "
                "Remove the stale entry or set collection_args.verify_amc_host_key to false"
            )
        if isinstance(exc, (socket.timeout, TimeoutError)):
            return (
                f"the AMC at {target} accepted the connection but did not complete the SSH login "
                "in time. sshd on the AMC may still be starting"
            )
        if isinstance(exc, paramiko.SSHException):
            text = str(exc)
            if "known_hosts" in text:
                return (
                    f"the AMC host key for {args.amc_host} is not in known_hosts and "
                    "collection_args.verify_amc_host_key is true"
                )
            if "banner" in text.lower():
                return (
                    f"the AMC at {target} accepted the connection but did not answer as an SSH "
                    "server in time. sshd on the AMC may be down or still starting"
                )
            return f"SSH negotiation with the AMC at {target} failed: {text}"
        return f"the connection to the AMC at {target} failed during login: {exc}"

    # ---------------------------------------------------------------- entry point

    def collect_data(
        self, args: Optional[OobCperCollectorArgs] = None
    ) -> tuple[TaskResult, Optional[OobCperDataModel]]:
        if args is None:
            args = OobCperCollectorArgs()
        if not args.sources and not args.collect_dtb_cpers:
            self.result.message = "No CPER sources configured in collection_args.sources"
            self.result.status = ExecutionStatus.NOT_RAN
            return self.result, None

        data = OobCperDataModel()

        for source in (s for s in args.sources if s.controller == "BMC"):
            data.sources.append(
                self._collect_source(self.connection, source, args, data, sudo=args.sudo)
            )

        # DTB collection runs a firmware script on the AMC and deletes the files it generates,
        # so it is not allowed at the read-only PASSIVE level.
        collect_dtb = args.collect_dtb_cpers
        if collect_dtb and self.system_interaction_level < SystemInteractionLevel.INTERACTIVE:
            collect_dtb = False
            skip_reason = (
                f"system_interaction_level is {self.system_interaction_level.name}; generating "
                "DTB CPERs changes state on the AMC and requires INTERACTIVE"
            )
            data.sources.append(
                CperSourceResult(
                    name=DTB_SOURCE_NAME,
                    controller="AMC",
                    path=DTB_CPER_DIR,
                    status="skipped",
                    error=skip_reason,
                )
            )
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"DTB CPERs not collected: {skip_reason}",
                data={"system_interaction_level": self.system_interaction_level.name},
                priority=EventPriority.WARNING,
                console_log=True,
            )

        amc_sources = [s for s in args.sources if s.controller == "AMC"]
        if amc_sources or collect_dtb:
            amc_shell, reason = self._open_amc_shell(args)
            if amc_shell is None:
                self._log_event(
                    category=EventCategory.SSH,
                    description=f"AMC CPERs not collected: {reason}",
                    data={
                        "amc_host": args.amc_host,
                        "amc_port": args.amc_port,
                        "amc_username": args.amc_username,
                        "sources": [s.path for s in amc_sources],
                    },
                    priority=EventPriority.ERROR,
                    console_log=True,
                )
                for source in amc_sources:
                    data.sources.append(
                        CperSourceResult(
                            name=source.name,
                            controller="AMC",
                            path=source.path,
                            status="error",
                            error=reason,
                        )
                    )
                if collect_dtb:
                    data.sources.append(
                        CperSourceResult(
                            name=DTB_SOURCE_NAME,
                            controller="AMC",
                            path=DTB_CPER_DIR,
                            status="error",
                            error=reason,
                        )
                    )
            else:
                try:
                    for source in amc_sources:
                        # AMC login is root; sudo is not needed there.
                        data.sources.append(
                            self._collect_source(amc_shell, source, args, data, sudo=False)
                        )
                    if collect_dtb:
                        data.sources.append(self._collect_dtb_cpers(amc_shell, args, data))
                finally:
                    amc_shell.client.close()

        self.result.message = self._summary(data)
        return self.result, data

    @staticmethod
    def _summary(data: OobCperDataModel) -> str:
        total = len(data.cper_files)
        found = [f"{s.controller}/{s.name}={s.cper_count}" for s in data.sources if s.cper_count]
        failed = [f"{s.controller}/{s.name}" for s in data.sources if s.status == "error"]
        message = f"Collected {total} CPER file(s)"
        if found:
            message += f" ({', '.join(found)})"
        if failed:
            message += f"; failed: {', '.join(failed)}"
        return message
