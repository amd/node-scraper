###############################################################################
#
# MIT License
#
# Copyright (c) 2025 Advanced Micro Devices, Inc.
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
import inspect
import types
from typing import (
    Annotated,
    Any,
    Callable,
    Literal,
    Optional,
    Type,
    Union,
    get_args,
    get_origin,
)

from pydantic import BaseModel, Field


class TypeClass(BaseModel):
    """Class to hold type class information"""

    type_class: Any
    # for a Literal type class this holds the full list of allowed values
    inner_type: Optional[Any] = None


class TypeData(BaseModel):
    """Class to hold type data information"""

    type_classes: list[TypeClass] = Field(default_factory=list)
    required: bool = False
    default: Any = None


class TypeUtils:

    @classmethod
    def get_generic_map(cls, class_type: Type[Any]) -> dict:
        """Get a map of generic type parameters to their actual types for a class

        Args:
            class_type (Type[Any]): class to check for generic types

        Returns:
            dict: map of generic type parameters to their actual types
        """
        generic_map: dict = {}
        for gen_base in getattr(class_type, "__orig_bases__", ()) or ():
            class_org = get_origin(gen_base)
            if class_org is None:
                continue
            args = get_args(gen_base)
            generic_map = dict(zip(class_org.__parameters__, args, strict=False))
            break

        return generic_map

    @classmethod
    def get_func_arg_types(
        cls, target: Callable, class_type: Optional[Type[Any]] = None
    ) -> dict[str, TypeData]:
        """Get argument type details for a function

        Args:
            target (Callable): function to check types
            class_type (Optional[Type[Any]], optional): class that the function belongs to, if any. Defaults to None.

        Returns:
            dict[str, TypeData]: map of argument names to TypeData objects containing type information
        """

        generic_map = {}

        if class_type:
            generic_map = cls.get_generic_map(class_type)

        type_map = {}
        skip_args = ["self"]
        for arg, param in inspect.signature(target).parameters.items():
            if arg in skip_args:
                continue

            type_data = TypeData()

            type_classes = cls.process_type(param.annotation)
            for type_class in type_classes:
                if type_class.type_class in generic_map:
                    type_class.type_class = generic_map[type_class.type_class]

            type_data.type_classes = type_classes
            if param.default is inspect.Parameter.empty:
                type_data.required = True
            else:
                type_data.default = param.default

            type_map[arg] = type_data

        return type_map

    @classmethod
    def build_type_class(cls, input_type: Any, origin: Any) -> TypeClass:
        """Build a TypeClass for a parameterized type

        Args:
            input_type (Any): parameterized type, e.g. list[str] or Literal["a", "b"]
            origin (Any): origin of the type

        Returns:
            TypeClass: type class with inner type details
        """
        if origin is Literal:
            # args of a Literal are values rather than types, so keep all of them
            return TypeClass(type_class=Literal, inner_type=list(get_args(input_type)))

        return TypeClass(
            type_class=origin,
            inner_type=next((arg for arg in get_args(input_type) if arg is not type(None)), None),
        )

    @classmethod
    def process_type(cls, input_type: type[Any]) -> list[TypeClass]:
        """Process a type to extract its class and any inner types

        Args:
            input_type (type[Any]): type to process

        Returns:
            list[TypeClass]: list of TypeClass objects containing type class and inner type information
        """
        origin = get_origin(input_type)
        if origin is Annotated:
            input_type = get_args(input_type)[0]
            origin = get_origin(input_type)
        if origin is None:
            return [TypeClass(type_class=input_type)]
        if origin is Union or getattr(types, "UnionType", None) is origin:
            type_classes = []
            input_types = [arg for arg in input_type.__args__ if arg is not type(None)]
            for type_item in input_types:
                origin = get_origin(type_item)
                if origin is Annotated:
                    type_item = get_args(type_item)[0]
                    origin = get_origin(type_item)
                if origin is None:
                    type_classes.append(TypeClass(type_class=type_item))
                else:
                    type_classes.append(cls.build_type_class(type_item, origin))

            return type_classes
        else:
            return [cls.build_type_class(input_type, origin)]

    @classmethod
    def get_model_types(cls, model: type[BaseModel]) -> dict[str, TypeData]:
        """Get model attribute type details for a pydantic model

        Args:
            model (type[BaseModel]): model to check types

        Returns:
            dict[str, TypeData]: map of type info
        """
        type_map = {}
        for name, field in model.model_fields.items():
            type_map[name] = TypeData(
                type_classes=cls.process_type(field.annotation),
                required=field.is_required(),
                default=(
                    field.default_factory() if callable(field.default_factory) else field.default
                ),
            )

        return type_map

    @staticmethod
    def filter_to_model_fields(
        model: Union[BaseModel, Type[BaseModel]], data: dict[str, Any]
    ) -> dict[str, Any]:
        """Keep only the entries of ``data`` whose keys are fields of a pydantic model

        Use this to apply shared (global) arguments to a model that forbids extra keys, so keys
        meant for other models are dropped instead of raising a validation error.

        Args:
            model (Union[BaseModel, Type[BaseModel]]): model class or instance whose fields are allowed
            data (dict[str, Any]): arguments to filter; not modified

        Returns:
            dict[str, Any]: new dict with only the keys that are fields of the model
        """
        model_cls = model if isinstance(model, type) else type(model)
        return {key: value for key, value in data.items() if key in model_cls.model_fields}
