"""sqlglot validator: safety layer 1 (allowlists, never blocklists)."""
import re
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

APPROVED_TABLES = frozenset({"fact_invoice_line", "fact_invoice", "dim_customer", "dim_product"})
APPROVED_SCHEMA = "analytics"
# Columns of the approved views. tests/test_validator.py compares this with the live analytics
# schema, so it cannot drift from db/transform.sql.
APPROVED_COLUMNS: dict[str, frozenset[str]] = {
    "fact_invoice_line": frozenset({"line_id", "invoice_no", "stock_code", "quantity", "unit_price", "line_amount"}),
    "fact_invoice": frozenset({"invoice_no", "invoice_date", "customer_id", "country", "is_cancellation"}),
    "dim_customer": frozenset({"customer_id", "country", "first_purchase_date"}),
    "dim_product": frozenset({"stock_code", "description"}),
}
_ALL_COLUMNS = frozenset().union(*APPROVED_COLUMNS.values())
ALLOWED_FUNCTIONS = frozenset({
    "SUM", "COUNT", "AVG", "MIN", "MAX", "ROUND", "COALESCE", "NULLIF", "ABS",
    "CAST", "DATE_TRUNC", "EXTRACT", "LOWER", "UPPER", "TRIM", "LENGTH",
    "CEIL", "CEILING", "FLOOR", "GREATEST", "LEAST", "CASE",
    "ROW_NUMBER", "RANK", "DENSE_RANK", "LAG", "LEAD",
})
MAX_SQL_CHARS = 6000
MAX_JOINS = 6
MAX_FACT_LINE_REFS = 2  # per SELECT scope
MAX_FACT_LINE_REFS_TOTAL = 4  # whole statement, across subqueries/CTEs


def _classes(*names: str) -> tuple:
    return tuple(getattr(exp, n) for n in names if hasattr(exp, n))


DML_NODES = _classes("Insert", "Update", "Delete", "Merge", "Into", "Lock", "Copy")
DDL_NODES = _classes(
    "Create", "Drop", "Alter", "TruncateTable", "Command", "Set", "Use",
    "Transaction", "Commit", "Rollback", "Grant", "Revoke",
)
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    category: str | None = None
    reason: str | None = None
    sql: str | None = None
    name: str | None = None  # offending function or column name, when the block is about one


def _block(category: str, reason: str, name: str | None = None) -> ValidationResult:
    return ValidationResult(False, category, reason, None, name)


# sqlglot node classes whose canonical name differs from the PostgreSQL function they render as
_NODE_ALIASES = {"TIMESTAMP_TRUNC": "DATE_TRUNC", "DATE_TRUNC": "DATE_TRUNC"}


def _func_name(node: exp.Expression) -> str:
    """Name taken from the node itself, never from rendered SQL text."""
    if isinstance(node, exp.Anonymous):
        return str(node.name).upper()
    name = type(node).sql_name().upper()
    return _NODE_ALIASES.get(name, name)


def _ident_key(ident) -> str:
    """Postgres identifier rules: unquoted folds to lowercase, quoted is exact."""
    if isinstance(ident, exp.Identifier):
        return ident.name if ident.args.get("quoted") else ident.name.lower()
    return str(ident).lower()


def _cte_names(with_: exp.With) -> list[str]:
    return [_ident_key(c.args["alias"].this) for c in with_.expressions if c.alias]


def _visible_ctes(table: exp.Table) -> set[str]:
    """CTE names this reference may resolve to: WITHs of enclosing queries, and for a reference
    inside a CTE body only the CTEs declared before it."""
    visible: set[str] = set()
    child: exp.Expression = table
    node = table.parent
    while node is not None:
        if isinstance(node, exp.CTE) and isinstance(node.parent, exp.With):
            with_ = node.parent
            names = _cte_names(with_)
            idx = with_.expressions.index(node)
            visible.update(names[:idx])
            if with_.args.get("recursive"):
                visible.update(names)
        elif isinstance(node, exp.Query):
            with_ = node.args.get("with_")
            if isinstance(with_, exp.With) and child is not with_:
                visible.update(_cte_names(with_))
        child = node
        node = node.parent
    return visible


def _trivially_true(condition: exp.Expression | None) -> bool:
    """True for join conditions that do not really relate the two sides."""
    if condition is None:
        return True
    if isinstance(condition, exp.Paren):
        return _trivially_true(condition.this)
    if isinstance(condition, exp.Boolean):
        return bool(condition.this)
    if isinstance(condition, exp.Or):
        return _trivially_true(condition.left) or _trivially_true(condition.right)
    if isinstance(condition, exp.And):
        return _trivially_true(condition.left) and _trivially_true(condition.right)
    if isinstance(condition, exp.Binary) and not isinstance(condition, exp.Connector):
        if isinstance(condition.left, exp.Literal) and isinstance(condition.right, exp.Literal):
            return True
        if condition.left == condition.right:  # a.x = a.x
            return True
    return not condition.find(exp.Column)


def _source_name(node: exp.Expression) -> str:
    return (node.alias_or_name or "").lower()


def _constrains_join(on: exp.Expression, right: str, left: set[str]) -> bool:
    """Some AND-conjunct must reference the joined source and a source to its left."""
    conjuncts = list(on.flatten()) if isinstance(on, exp.And) else [on]
    for conj in conjuncts:
        quals = {c.table.lower() for c in conj.find_all(exp.Column) if c.table}
        if right in quals and quals & left:
            return True
    return False


def _two_sided(condition: exp.Expression) -> bool:
    """A join condition must reference columns of at least two different sources."""
    return len({c.table.lower() for c in condition.find_all(exp.Column) if c.table}) >= 2


def _is_case_branch(node: exp.Expression) -> bool:
    parent = node.parent
    return (
        isinstance(node, exp.If)
        and isinstance(parent, exp.Case)
        and any(node is branch for branch in parent.args.get("ifs") or [])
    )


KEYWORD_FUNCTIONS = frozenset({
    "user", "current_role", "system_user", "session_user", "current_user", "current_catalog", "current_schema",
})


def _check_columns(tree: exp.Expression) -> ValidationResult | None:
    """Column allowlist. Deliberately simple (not full scope resolution):

    - a column qualified by an alias or name of an approved base table must be a column of that table;
    - a column qualified by a CTE or derived-table alias is not checked (its select list is checked itself);
    - an unqualified column must be an approved column of some approved table, or a name defined by
      the statement (select alias, CTE or derived-table column list).
    Limits: an unqualified name that belongs to a different approved table than the one in scope is not
    caught here (the database rejects it); only names outside the approved view schema are blocked.
    """
    base: dict[str, set[str]] = {}
    derived: set[str] = set()
    defined: set[str] = set()
    for table in tree.find_all(exp.Table):
        name = (table.name or "").lower()
        key = (table.alias_or_name or "").lower()
        if name in APPROVED_TABLES and not (table.db and table.db.lower() != APPROVED_SCHEMA):
            base.setdefault(key, set()).update(APPROVED_COLUMNS[name])
        else:
            derived.add(key)
    for node in tree.find_all(exp.Subquery, exp.CTE):
        if node.alias:
            derived.add(node.alias.lower())
    for node in tree.find_all(exp.Alias):
        defined.add(node.alias.lower())
    for node in tree.find_all(exp.TableAlias):
        defined.update(c.name.lower() for c in node.columns)

    for col in tree.find_all(exp.Column):
        if isinstance(col.this, exp.Star):
            qual = (col.table or "").lower()
            if qual and qual not in base and qual not in derived:
                return _block("restricted_data", f"unknown table alias: {qual}", qual)
            continue
        name = col.name.lower()
        qual = (col.table or "").lower()
        if col.catalog or (col.db and col.db.lower() != APPROVED_SCHEMA):
            return _block("restricted_data", f"column reference not approved: {col.sql()}")
        if not qual and name in KEYWORD_FUNCTIONS:
            return _block("restricted_data", f"column not approved: {name}", name)
        if qual:
            if qual in base:
                if name not in base[qual] and not (qual in derived):
                    return _block("restricted_data", f"column not approved: {qual}.{name}", name)
            elif qual not in derived:
                return _block("restricted_data", f"unknown table alias: {qual}", qual)
        elif name not in _ALL_COLUMNS and name not in defined:
            return _block("restricted_data", f"column not approved: {name}", name)
    return None


def validate(sql: str) -> ValidationResult:
    if not sql or not sql.strip():
        return _block("syntax", "empty query")
    if len(sql) > MAX_SQL_CHARS:
        return _block("expensive", f"query longer than {MAX_SQL_CHARS} characters")
    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except SqlglotError as exc:
        return _block("syntax", f"could not parse: {str(exc).splitlines()[0]}")
    if not statements:
        return _block("syntax", "no statement found")
    if len(statements) > 1:
        return _block("multi_statement", "only a single statement is allowed")
    tree = statements[0]

    if DML_NODES and tree.find(*DML_NODES):
        return _block("dml", "data-modifying or locking statements are not allowed")
    if DDL_NODES and tree.find(*DDL_NODES):
        return _block("ddl", "schema, session and administrative statements are not allowed")
    if not isinstance(tree, exp.Query):
        return _block("ddl", "only SELECT queries are allowed")

    fact_refs = 0
    fact_by_scope: dict[int, int] = {}
    for table in tree.find_all(exp.Table):
        name = (table.name or "").lower()
        schema = (table.db or "").lower()
        catalog = (table.catalog or "").lower()
        if not schema and not catalog and not name.startswith("pg_") and _ident_key(table.this) in _visible_ctes(table):
            continue
        if schema in ("pg_catalog", "information_schema") or name.startswith("pg_"):
            return _block("restricted_data", f"system catalog access is not allowed: {name or schema}")
        if catalog or not name or name not in APPROVED_TABLES or (schema and schema != APPROVED_SCHEMA):
            shown = ".".join(p for p in (catalog, schema, name) if p) or "(table function)"
            return _block("unapproved_table", f"table not approved: {shown}")
        if name == "fact_invoice_line":
            fact_refs += 1
            scope = table.find_ancestor(exp.Select)
            fact_by_scope[id(scope)] = fact_by_scope.get(id(scope), 0) + 1

    for func in tree.find_all(exp.Func):
        if isinstance(func, (exp.Connector, exp.Exists)):  # AND/OR/EXISTS are Func subclasses in newer sqlglot
            continue
        if _is_case_branch(func):  # WHEN ... THEN ... is exp.If inside a CASE; IF(...) as a function stays blocked
            continue
        name = _func_name(func)
        if name not in ALLOWED_FUNCTIONS:
            return _block("unapproved_function", f"function not approved: {name or 'unknown'}", name.lower())

    for with_ in tree.find_all(exp.With):
        if with_.args.get("recursive"):
            return _block("expensive", "WITH RECURSIVE is not allowed")
        for name in _cte_names(with_):
            if name in APPROVED_TABLES or name.startswith("pg_") or name == "information_schema":
                return _block("unapproved_table", f"CTE name shadows a real table: {name}")

    for cast in tree.find_all(exp.Cast, exp.TryCast):
        if isinstance(cast.to, exp.ObjectIdentifier) or (
            isinstance(cast.to, exp.DataType) and cast.to.this == exp.DType.USERDEFINED
        ):  # ::regclass, ::regproc ... resolve catalog objects
            return _block("restricted_data", "casts to object-identifier types are not allowed")

    joins = list(tree.find_all(exp.Join))
    if len(joins) > MAX_JOINS:
        return _block("expensive", f"more than {MAX_JOINS} joins")
    if fact_refs > MAX_FACT_LINE_REFS_TOTAL or any(n > MAX_FACT_LINE_REFS for n in fact_by_scope.values()):
        return _block("expensive", "fact_invoice_line referenced too many times")
    for select in tree.find_all(exp.Select):
        from_ = select.args.get("from_")
        left = {_source_name(from_.this)} if from_ is not None else set()
        for join in select.args.get("joins") or []:
            right = _source_name(join.this)
            on = join.args.get("on")
            if on and not _constrains_join(on, right, left):
                return _block("expensive", "every join needs a real join condition")
            left.add(right)

    for join in joins:
        kind = str(join.args.get("kind") or "").upper()
        on, using = join.args.get("on"), join.args.get("using")
        if kind == "CROSS" or not (on or using) or (on and (_trivially_true(on) or not _two_sided(on))):
            return _block("expensive", "every join needs a real join condition")

    blocked = _check_columns(tree)
    if blocked is not None:
        return blocked

    return ValidationResult(True, sql=tree.sql(dialect="postgres", comments=False))
