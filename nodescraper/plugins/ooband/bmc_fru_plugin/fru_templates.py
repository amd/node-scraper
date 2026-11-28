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
"""Fixed catalogue of standard DMTF Redfish schema paths that terminate in an ``Assembly``
sub-resource, and the merged-prefix tree built from it that drives auto-discovery.

Earlier versions of auto_discover walked the resource graph generically: starting from a root
body, it read whichever schema-defined link keys (``Processors``, ``Assembly``, ...) that body
happened to advertise and followed them, however deep the graph went. That is simple but
unfocused: it has to visit (and parse for FRU records) every resource it stumbles across, not
just the ones that can actually carry FRU/Assembly data.

This module instead encodes the complete, fixed set of standard Redfish resource paths that can
end in an ``Assembly`` sub-resource (DMTF-published schema shapes only; no vendor- or
customer-specific endpoints). ``ASSEMBLY_TEMPLATE_TREE`` merges every template's shared path
prefixes into one tree (see nodescraper.connection.redfish.build_template_tree) so a resource
type reachable from more than one template (for example ``Chassis``) is only ever fetched once
per discovered instance, regardless of how many templates branch from it.
"""

from nodescraper.connection.redfish import RedfishTemplateNode, build_template_tree

# Standard DMTF Redfish schema paths, rooted at the service root, that terminate in an
# "Assembly" sub-resource. "{PlaceholderId}" marks a collection whose members must be
# enumerated (via a Redfish GET of the collection immediately before it) to discover real
# instance paths; the literal segments around it are fixed, publicly documented resource/
# collection names. Every path ends in the literal resource name "Assembly".
ASSEMBLY_TEMPLATES: tuple[str, ...] = (
    "/redfish/v1/Cables/{CableId}/Assembly",
    "/redfish/v1/Chassis/{ChassisId}/Assembly",
    "/redfish/v1/Systems/{ComputerSystemId}/Storage/{StorageId}/Drives/{DriveId}/Assembly",
    "/redfish/v1/Chassis/{ChassisId}/Drives/{DriveId}/Assembly",
    "/redfish/v1/Systems/{ComputerSystemId}/Memory/{MemoryId}/Assembly",
    "/redfish/v1/Chassis/{ChassisId}/NetworkAdapters/{NetworkAdapterId}/Assembly",
    "/redfish/v1/Chassis/{ChassisId}/PCIeDevices/{PCIeDeviceId}/Assembly",
    "/redfish/v1/Systems/{ComputerSystemId}/PCIeDevices/{PCIeDeviceId}/Assembly",
    "/redfish/v1/Chassis/{ChassisId}/Power/PowerSupplies/{PowerSupplyId}/Assembly",
    "/redfish/v1/Systems/{ComputerSystemId}/Processors/{ProcessorId}/Assembly",
    "/redfish/v1/Chassis/{ChassisId}/NetworkAdapters/{NetworkAdapterId}/Processors/{ProcessorId}/Assembly",
    "/redfish/v1/Systems/{ComputerSystemId}/Storage/{StorageId}/StorageControllers/{StorageControllerId}/Assembly",
    "/redfish/v1/Systems/{ComputerSystemId}/Storage/{StorageId}/Controllers/{StorageControllerId}/Assembly",
    "/redfish/v1/Storage/{StorageId}/StorageControllers/{StorageControllerId}/Assembly",
    "/redfish/v1/Storage/{StorageId}/Controllers/{StorageControllerId}/Assembly",
    "/redfish/v1/Chassis/{ChassisId}/Thermal/Fans/{FanId}/Assembly",
    "/redfish/v1/Chassis/{ChassisId}/ThermalSubsystem/Fans/{FanId}/Assembly",
    "/redfish/v1/Chassis/{ChassisId}/PowerSubsystem/PowerSupplies/{PowerSupplyId}/Assembly",
    "/redfish/v1/PowerEquipment/PowerShelves/{PowerDistributionId}/PowerSupplies/{PowerSupplyId}/Assembly",
    "/redfish/v1/Chassis/{ChassisId}/PowerSubsystem/Batteries/{BatteryId}/Assembly",
    "/redfish/v1/Chassis/{ChassisId}/ThermalSubsystem/Heaters/{HeaderId}/Assembly",
    "/redfish/v1/ThermalEquipment/CDUs/{CoolingUnitId}/Assembly",
    "/redfish/v1/ThermalEquipment/ImmersionUnits/{CoolingUnitId}/Assembly",
    "/redfish/v1/ThermalEquipment/HeatExchangers/{CoolingUnitId}/Assembly",
    "/redfish/v1/ThermalEquipment/RPUs/{CoolingUnitId}/Assembly",
    "/redfish/v1/ThermalEquipment/CDUs/{CoolingUnitId}/Reservoirs/{ReservoirId}/Assembly",
    "/redfish/v1/ThermalEquipment/ImmersionUnits/{CoolingUnitId}/Reservoirs/{ReservoirId}/Assembly",
    "/redfish/v1/ThermalEquipment/HeatExchangers/{CoolingUnitId}/Reservoirs/{ReservoirId}/Assembly",
    "/redfish/v1/ThermalEquipment/RPUs/{CoolingUnitId}/Reservoirs/{ReservoirId}/Assembly",
    "/redfish/v1/ThermalEquipment/CDUs/{CoolingUnitId}/Pumps/{PumpId}/Assembly",
    "/redfish/v1/ThermalEquipment/ImmersionUnits/{CoolingUnitId}/Pumps/{PumpId}/Assembly",
    "/redfish/v1/ThermalEquipment/HeatExchangers/{CoolingUnitId}/Pumps/{PumpId}/Assembly",
    "/redfish/v1/ThermalEquipment/RPUs/{CoolingUnitId}/Pumps/{PumpId}/Assembly",
    "/redfish/v1/ThermalEquipment/CDUs/{CoolingUnitId}/Filters/{FilterId}/Assembly",
    "/redfish/v1/ThermalEquipment/CDUs/{CoolingUnitId}/Reservoirs/{ReservoirId}/Filters/{FilterId}/Assembly",
    "/redfish/v1/ThermalEquipment/CDUs/{CoolingUnitId}/Pumps/{PumpId}/Filters/{FilterId}/Assembly",
    "/redfish/v1/ThermalEquipment/ImmersionUnits/{CoolingUnitId}/Filters/{FilterId}/Assembly",
    "/redfish/v1/ThermalEquipment/ImmersionUnits/{CoolingUnitId}/Reservoirs/{ReservoirId}/Filters/{FilterId}/Assembly",
    "/redfish/v1/ThermalEquipment/ImmersionUnits/{CoolingUnitId}/Pumps/{PumpId}/Filters/{FilterId}/Assembly",
    "/redfish/v1/ThermalEquipment/HeatExchangers/{CoolingUnitId}/Filters/{FilterId}/Assembly",
    "/redfish/v1/ThermalEquipment/HeatExchangers/{CoolingUnitId}/Reservoirs/{ReservoirId}/Filters/{FilterId}/Assembly",
    "/redfish/v1/ThermalEquipment/HeatExchangers/{CoolingUnitId}/Pumps/{PumpId}/Filters/{FilterId}/Assembly",
    "/redfish/v1/ThermalEquipment/RPUs/{CoolingUnitId}/Filters/{FilterId}/Assembly",
    "/redfish/v1/ThermalEquipment/RPUs/{CoolingUnitId}/Reservoirs/{ReservoirId}/Filters/{FilterId}/Assembly",
    "/redfish/v1/ThermalEquipment/RPUs/{CoolingUnitId}/Pumps/{PumpId}/Filters/{FilterId}/Assembly",
)

ASSEMBLY_TEMPLATE_TREE: RedfishTemplateNode = build_template_tree(
    ASSEMBLY_TEMPLATES, terminal="Assembly"
)
