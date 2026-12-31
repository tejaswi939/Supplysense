"""Input types shared by forms and file imports. Limits match the database columns."""
from decimal import Decimal
from typing import Annotated

from pydantic import Field, StringConstraints

Text = lambda n: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=n)]  # noqa: E731
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50, pattern=r"^[\w./ -]+$")]
Phone = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\+?[0-9 -]{7,19}$")]
Id = Annotated[int, Field(ge=1, le=2**63 - 1)]
Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
Size = Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=6)]
Rate = Annotated[Decimal, Field(ge=0, le=1, max_digits=5, decimal_places=4)]
Quantity = Annotated[Decimal, Field(gt=0, max_digits=11, decimal_places=3)]
Limit = Annotated[Decimal, Field(ge=0, max_digits=11, decimal_places=3)]
Days = Annotated[Decimal, Field(ge=0, le=730, max_digits=7, decimal_places=4)]
Latitude = Annotated[Decimal, Field(ge=-90, le=90, decimal_places=6)]
Longitude = Annotated[Decimal, Field(ge=-180, le=180, decimal_places=6)]
