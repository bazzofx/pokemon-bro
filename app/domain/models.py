from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator

NonBlankStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Transaction(BaseModel):
    """One completed sale."""

    # strict: price must already be a Decimal, so a float can never slip in.
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    price: Decimal = Field(gt=0, allow_inf_nan=False)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    sale_date: date
    condition: NonBlankStr
    is_graded: bool
    source: NonBlankStr
    retrieved_at: AwareDatetime
    title: str | None = None
    url: str | None = None

    @field_validator("sale_date")
    @classmethod
    def _not_in_future(cls, value: date) -> date:
        # System-local date: just after midnight BST, a UK sale "today" is still
        # tomorrow in UTC. docker-compose.yml sets TZ for this reason.
        if value > date.today():
            raise ValueError("sale date is in the future")
        return value
