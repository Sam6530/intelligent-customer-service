"""Permissions for staff operations on current ticket data supplied by B."""

from dataclasses import dataclass
from typing import Literal
from importlib.util import find_spec

if find_spec("app.identity.contracts"):
    from app.identity.contracts import ALL_CAMPUS_CATEGORIES
else:
    ALL_CAMPUS_CATEGORIES = frozenset({
        "ACADEMIC", "FINANCIAL_AID", "DORM_LOGISTICS", "NETWORK_CARD",
        "FINANCE", "STUDENT_AFFAIRS", "GENERAL",
    })

from .access import Principal
from .errors import IdentityError


@dataclass(frozen=True)
class TicketAccess:
    category: str
    status: str
    assignee_id: str | None = None


def staff_categories(actor: Principal) -> frozenset[str]:
    """Apply this scope to both the paginated query and the count."""
    if "admin" in actor.roles:
        return ALL_CAMPUS_CATEGORIES
    if "staff" not in actor.roles or not actor.ticket_categories:
        raise IdentityError(403, "TICKET_FORBIDDEN", "无权访问工单")
    if "*" in actor.ticket_categories:
        return ALL_CAMPUS_CATEGORIES
    return actor.ticket_categories & ALL_CAMPUS_CATEGORIES


def require_ticket_access(actor: Principal, category: str) -> None:
    if category not in staff_categories(actor):
        raise IdentityError(403, "TICKET_FORBIDDEN", "无权访问工单")


def authorize_ticket_action(
    actor: Principal,
    ticket: TicketAccess,
    action: Literal["claim", "assign", "reply", "close"],
    *,
    target: Principal | None = None,
) -> str:
    """Return the allowed next state. B reads and writes within the same transaction."""
    if action in ("claim", "assign"):
        require_ticket_access(actor, ticket.category)
        if action == "claim" and (ticket.status != "OPEN" or ticket.assignee_id):
            raise IdentityError(409, "ALREADY_CLAIMED", "工单已被认领")
        if action == "assign":
            if "admin" not in actor.roles and not actor.dispatch_categories.intersection({"*", ticket.category}):
                raise IdentityError(403, "DISPATCH_FORBIDDEN", "没有分派权限")
            if target is None:
                raise IdentityError(422, "ASSIGNEE_REQUIRED", "请选择处理人")
            require_ticket_access(target, ticket.category)
            if ticket.assignee_id == target.id:
                raise IdentityError(409, "SAME_HANDLER", "请另选处理人")
        if ticket.status in ("OPEN", "ASSIGNED", "REPLIED"):
            return "ASSIGNED"
    elif action in ("reply", "close"):
        if "admin" not in actor.roles:
            require_ticket_access(actor, ticket.category)
            if actor.id != ticket.assignee_id:
                raise IdentityError(403, "TICKET_FORBIDDEN", "无权处理工单")
        if ticket.assignee_id:
            if action == "reply" and ticket.status in ("ASSIGNED", "REPLIED"):
                return "REPLIED"
            if action == "close" and ticket.status == "REPLIED":
                return "CLOSED"
    else:
        raise IdentityError(422, "INVALID_TICKET_ACTION", "工单操作无效")
    raise IdentityError(409, "TICKET_STATE_CONFLICT", "当前工单状态不允许此操作")
