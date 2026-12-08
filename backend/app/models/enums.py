"""Domain vocabularies. Stored as plain strings so migrations stay simple."""

from enum import StrEnum


class UserRole(StrEnum):
    """Decided on every sign-in from CRM_ADMIN_EMAILS, not stored as a grant.

    ADMIN sees every lead and may delete, assign, import, export and change
    settings. USER sees the leads they created or that are assigned to them.
    """

    ADMIN = "admin"
    USER = "user"


class LeadStatus(StrEnum):
    """Where a lead sits in the funnel.

    NEW is un-reviewed. QUALIFIED / DISQUALIFIED is the human judgement call;
    the rest track what happened after.
    """

    NEW = "new"
    QUALIFIED = "qualified"
    CONTACTED = "contacted"
    CONVERTED = "converted"
    DISQUALIFIED = "disqualified"
    LOST = "lost"


#: Still being worked — counts toward the open pipeline and follow-up reminders.
OPEN_STATUSES = (LeadStatus.NEW, LeadStatus.QUALIFIED, LeadStatus.CONTACTED)
#: Closing a lead into one of these needs a stated reason.
REASON_REQUIRED = (LeadStatus.DISQUALIFIED, LeadStatus.LOST)


class LeadSource(StrEnum):
    COMMENT = "comment"
    MESSAGE = "message"
    EMAIL = "email"
    WEB_FORM = "web_form"
    REFERRAL = "referral"
    EVENT = "event"
    IMPORT = "import"
    MANUAL = "manual"
    #: A company found by the Lead Finder and accepted by a person.
    DISCOVERY = "discovery"


class ActivityKind(StrEnum):
    # Logged by a person.
    NOTE = "note"
    CALL = "call"
    EMAIL = "email"
    MEETING = "meeting"
    #: A chat message sent to them (WhatsApp, DM).
    MESSAGE = "message"
    # Recorded by the system.
    CREATED = "created"
    STATUS = "status"
    UPDATED = "updated"
    MERGED = "merged"
    #: A task added, done, reopened, rescheduled or removed.
    TASK = "task"
    #: The AI assistant's work (a score). Never triggers more AI work.
    AI = "ai"


#: What the "log activity" endpoint accepts.
LOGGABLE_KINDS = (ActivityKind.NOTE, ActivityKind.CALL, ActivityKind.EMAIL, ActivityKind.MEETING,
                  ActivityKind.MESSAGE)
#: Logging one of these counts as having been in touch.
CONTACT_KINDS = (ActivityKind.CALL, ActivityKind.EMAIL, ActivityKind.MEETING, ActivityKind.MESSAGE)
