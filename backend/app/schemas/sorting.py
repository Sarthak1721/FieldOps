"""Sort parameters, expressed as enums so they cannot be injected.

THE VULNERABILITY THIS CLOSES

The obvious way to add sorting is to accept a string and interpolate it:

    stmt = text(f"SELECT * FROM assets ORDER BY {sort}")   # NEVER DO THIS

`?sort=name; DROP TABLE assets --` then does exactly what it looks like. Bound
parameters do NOT help here: a database will not accept a placeholder in an
ORDER BY position, because the identifier has to be known when the statement
is planned. So there is no "just parameterise it" escape hatch — you must
constrain the input itself.

An ALLOWLIST is the only correct answer, and an Enum is an allowlist that
also documents itself in OpenAPI and is validated by FastAPI before your code
runs. Anything not in the enum is a 422 before a query is ever built.

The general rule: user input can be a VALUE in SQL. It can never be an
IDENTIFIER (a table, a column, a direction) unless you have mapped it through
an allowlist you wrote.
"""

import enum


class AssetSortField(str, enum.Enum):
    """Columns a client is permitted to sort by.

    Deliberately NOT every column. Sorting by an unindexed column on a large
    table is a full sequential scan plus an external sort — an accidental
    denial-of-service that any client can trigger with a query parameter.
    Only expose what you are willing to have sorted at scale.

    Absent on purpose: `notes` (unbounded TEXT, expensive to sort) and
    `deleted_at` (an implementation detail clients should not see).
    """

    TAG = "tag"
    NAME = "name"
    STATUS = "status"
    CRITICALITY = "criticality"
    INSTALLED_ON = "installed_on"
    CREATED_AT = "created_at"
    UPDATED_AT = "updated_at"


class SortOrder(str, enum.Enum):
    """Direction. Two values, so injection is not even expressible."""

    ASC = "asc"
    DESC = "desc"
