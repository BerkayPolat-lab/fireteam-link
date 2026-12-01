"""Strict operator inputs, including geometry validation from decision 0016."""

import math
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator
from shapely.geometry import Polygon as Shape

from fireteam_link.protocol.constants import (
    PI_GEOFENCE_AREA_MAX_M2,
    PI_GEOFENCE_AREA_MIN_M2,
    PI_GEOFENCE_POSITIONS_MAX,
    PI_GEOFENCE_POSITIONS_MIN,
)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class LoginIn(Input):
    passphrase: str = Field(min_length=1, max_length=256)


class MessageIn(Input):
    client_ref: str = Field(pattern=r"^[A-Za-z0-9_-]{16,64}$")
    text: str = Field(min_length=1, max_length=48, pattern=r"^[\x20-\x7E]{1,48}$")
    recipients: Literal["all"] | list[Annotated[StrictInt, Field(ge=1, le=253)]]

    @model_validator(mode="after")
    def unique_recipients(self) -> Self:
        if isinstance(self.recipients, list) and (
            not 1 <= len(self.recipients) <= 253
            or len(set(self.recipients)) != len(self.recipients)
        ):
            raise ValueError("recipients must be a nonempty list of unique tracker IDs")
        return self


class Polygon(Input):
    type: Literal["Polygon"]
    coordinates: list[list[list[float]]]

    @model_validator(mode="after")
    def valid_polygon(self) -> Self:
        if len(self.coordinates) != 1:
            raise ValueError("exactly one polygon ring is required")
        ring = self.coordinates[0]
        if not PI_GEOFENCE_POSITIONS_MIN <= len(ring) <= PI_GEOFENCE_POSITIONS_MAX:
            raise ValueError("a ring needs 4 to 200 positions")
        if any(len(p) != 2 or not -180 <= p[0] <= 180 or not -90 <= p[1] <= 90 for p in ring):
            raise ValueError("positions must be [longitude, latitude] in WGS 84")
        if ring[0] != ring[-1]:
            raise ValueError("the polygon ring must be closed")
        shape = Shape(ring)
        if not shape.is_valid or not shape.is_simple:
            raise ValueError("the polygon must be valid and simple")
        # Local equal-area cylindrical projection. Coordinates remain WGS 84 in storage.
        # Reject dateline crossings rather than silently treating a small fence as a huge one.
        if max(p[0] for p in ring) - min(p[0] for p in ring) > 180:
            raise ValueError("polygons may not cross the antimeridian")
        radius = 6_371_008.8
        area = Shape(
            [
                (radius * math.radians(lon), radius * math.sin(math.radians(lat)))
                for lon, lat in ring
            ]
        ).area
        if not PI_GEOFENCE_AREA_MIN_M2 <= area <= PI_GEOFENCE_AREA_MAX_M2:
            raise ValueError("polygon area must be between 100 square metres and 100 square km")
        return self


class GeofenceIn(Input):
    name: str = Field(min_length=1, max_length=40)
    polygon: Polygon
