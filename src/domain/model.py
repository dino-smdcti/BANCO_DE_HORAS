from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Optional
from enum import Enum
import calendar
import re

from src.config import (
        ANOMALY_STAGE_FLAGS,
        CORRECTION_STATUS_APPROVED,
        CORRECTION_STATUS_PENDING,
        CORRECTION_STATUS_REJECTED,
        DEFAULT_ANALYSIS_START_DATE,
        LAST_WORKDAY_WEEKDAY,
        MANAGER_NOTES_VACATION,
        ROTATION_CYCLE_DAYS,
)
from src.domain.time_utils import minutes_between


class UserRole(str, Enum):
        ADMIN = "admin"
        MANAGER = "manager"
        GESTOR = "gestor"
        EMPLOYEE = "employee"

        @classmethod
        def _missing_(cls, value):
                """Allow case-insensitive lookup of role strings."""
                return _find_member(cls, value, str.lower)


class ScheduleType(str, Enum):
        STANDARD = "STANDARD"
        ROTATION_12X36 = "ROTATION_12X36"

        @classmethod
        def _missing_(cls, value):
                """Resolve case-insensitive and legacy values (e.g. "12X36")."""
                return _resolve_schedule_type(cls, value)


class PontoStatus(str, Enum):
        ON_TIME = "No Horário"
        LATE = "Atrasado"
        MISSING = "Faltante"
        JUSTIFIED = "Justificado"
        REJECTED = "Rejeitado"
        CORRECTED = "Corrigido"
        DISMISSED = "Dispensado"


@dataclass
class CompanySettings:
        lat: float
        lon: float
        start_analysis_date: date = DEFAULT_ANALYSIS_START_DATE


@dataclass
class Team:
        name: str
        secretariat: Optional[str] = None
        team_id: Optional[int] = None
        lead_user_id: Optional[int] = None


@dataclass
class TeamTask:
        """An objective to achieve on a team, fulfilled through its checklist.

        A task can also be a key result / initiative of an OKR objective
        (``Accomplishment``): the objective progress is derived from the linked
        cards on the Kanban board.
        """
        team_id: int
        title: str
        description: Optional[str] = None
        assignee_id: Optional[int] = None
        due_date: Optional[date] = None
        event_id: Optional[int] = None
        accomplishment_id: Optional[int] = None
        status: str = "backlog"
        created_by: Optional[int] = None
        created_at: datetime = field(default_factory=datetime.now)
        task_id: Optional[int] = None


@dataclass
class TaskChecklistItem:
        """A sub-checkbox under a TeamTask, with its own done flag."""
        task_id: int
        label: str
        done: bool = False
        checklist_item_id: Optional[int] = None


@dataclass
class Accomplishment:
        """A team goal ("meta") recorded over a period, with a target date and points."""
        team_id: int
        title: str
        description: Optional[str] = None
        start_date: date = None
        end_date: Optional[date] = None
        target_date: Optional[date] = None
        points: int = 0
        achieved_by_user_id: Optional[int] = None
        created_by: Optional[int] = None
        created_at: datetime = field(default_factory=datetime.now)
        accomplishment_id: Optional[int] = None


@dataclass
class Idea:
        """A brainstorming idea or kaizen (improvement) posted by a team member."""
        team_id: int
        title: str
        author_user_id: int
        category: str = "idea"
        description: Optional[str] = None
        status: str = "open"
        review_date: Optional[date] = None
        review_owner: Optional[str] = None
        created_at: datetime = field(default_factory=datetime.now)
        idea_id: Optional[int] = None


@dataclass
class IdeaVote:
        """A single vote for an idea; one per (idea_id, voter_id)."""
        idea_id: int
        voter_user_id: int
        vote_id: Optional[int] = None


@dataclass
class S5Audit:
        """A periodic 5S audit for a sector/team with a pass-fail checklist and score."""
        team_id: int
        date: date
        auditor_id: int
        score: float = 0.0
        notes: Optional[str] = None
        s5_audit_id: Optional[int] = None


@dataclass
class S5Item:
        """A single verifiable 5S checklist item within an audit."""
        s5_audit_id: int
        label: str
        passed: bool = False
        s5_item_id: Optional[int] = None


@dataclass
class WikiArticle:
        """An internal wiki article, team-scoped or public."""
        title: str
        body: str
        author_id: int
        team_id: Optional[int] = None
        updated_at: datetime = field(default_factory=datetime.now)
        wiki_article_id: Optional[int] = None


@dataclass
class Kudos:
        """A peer recognition message within the team feed."""
        team_id: int
        giver_id: int
        receiver_id: int
        message: str
        created_at: datetime = field(default_factory=datetime.now)
        kudo_id: Optional[int] = None


@dataclass
class TeamEvent:
        """An internal calendar event such as a workshop or training."""
        team_id: int
        title: str
        date: date
        description: Optional[str] = None
        created_at: datetime = field(default_factory=datetime.now)
        event_id: Optional[int] = None


@dataclass
class WorkSchedule:
        user_id: int
        expected_arrival: time
        expected_lunch_start: Optional[time]
        expected_lunch_end: Optional[time]
        expected_departure: time
        tolerance_minutes: int = 15
        has_lunch_break: bool = True
        schedule_type: ScheduleType = ScheduleType.STANDARD
        rotation_start_date: Optional[date] = None
        schedule_id: Optional[int] = None

        def is_work_day(self, target_date: date) -> bool:
                return _is_work_day(self.schedule_type, self.rotation_start_date, target_date)

        def daily_target_minutes(self) -> int:
                return _daily_target(self, self.expected_arrival, self.expected_lunch_start, self.expected_lunch_end, self.expected_departure)


@dataclass
class JourneyType:
        name: str
        expected_arrival: time
        expected_lunch_start: Optional[time]
        expected_lunch_end: Optional[time]
        expected_departure: time
        tolerance_minutes: int = 15
        has_lunch_break: bool = True
        schedule_type: ScheduleType = ScheduleType.STANDARD
        journey_id: Optional[int] = None


@dataclass
class Holiday:
        holiday_date: date
        description: str
        is_mandatory: bool = True


@dataclass
class Vacation:
        user_id: int
        start_date: date
        end_date: date
        vacation_id: Optional[int] = None


@dataclass
class Attestation:
        user_id: int
        start_date: date
        end_date: date
        cid: Optional[str] = None
        start_time: Optional[time] = None
        end_time: Optional[time] = None
        created_at: datetime = field(default_factory=datetime.now)
        attestation_id: Optional[int] = None

        @property
        def covers_full_day(self) -> bool:
                return self.start_time is None and self.end_time is None

        def covers(self, target_date: date) -> bool:
                return self.start_date <= target_date <= self.end_date


@dataclass
class Facultativo:
        start_date: date
        end_date: date
        description: str
        start_time: Optional[time] = None
        end_time: Optional[time] = None
        created_at: datetime = field(default_factory=datetime.now)
        facultativo_id: Optional[int] = None

        @property
        def covers_full_day(self) -> bool:
                return self.start_time is None and self.end_time is None

        def covers(self, target_date: date) -> bool:
                return self.start_date <= target_date <= self.end_date


@dataclass
class Notification:
        user_id: int
        message: str
        created_at: datetime
        is_read: bool = False
        notification_id: Optional[int] = None


@dataclass
class AuthToken:
        """A server-side, single-use, revocable token (reset / invite flows).

        Only the SHA-256 hash of the raw token is persisted; the raw value is
        handed to the user once in the emailed link and is never stored.
        """
        user_id: int
        token_hash: str
        kind: str
        expires_at: datetime
        used: bool = False
        created_at: datetime = field(default_factory=datetime.now)
        token_id: Optional[int] = None


@dataclass
class RateLimitEntry:
        """One recorded attempt against a rate-limited endpoint.

        Persisted in the DB (survives serverless cold starts and shares across
        instances). ``bucket`` is the thing we group by, e.g. ``login:<ip>`` or
        ``login:user:<user_id>``; ``created_at`` is used to count entries within
        a sliding window.
        """
        bucket: str
        created_at: datetime = field(default_factory=datetime.now)
        entry_id: Optional[int] = None


@dataclass
class AbsenceState:
        """DB-backed record of the last daily absence-check date (singleton row)."""
        last_check_date: Optional[date] = None
        updated_at: datetime = field(default_factory=datetime.now)
        state_id: Optional[int] = None


# (flag, reviewed, approved, excused) attribute names for each anomaly stage.
_ANOMALY_STAGES = ANOMALY_STAGE_FLAGS


@dataclass
class DailyPonto:
        user_id: int
        entry_date: date
        arrival: Optional[time] = None
        lunch_start: Optional[time] = None
        lunch_end: Optional[time] = None
        departure: Optional[time] = None
        location_data: str = ""
        status: PontoStatus = PontoStatus.ON_TIME
        notes: Optional[str] = None
        manager_notes: Optional[str] = None
        justification: Optional[str] = None
        has_lunch_break: bool = True
        ponto_id: Optional[int] = None
        excused_minutes: int = 0

        arrival_late: bool = False
        lunch_start_late: bool = False
        lunch_end_late: bool = False
        departure_early: bool = False

        arrival_late_reviewed: bool = False
        lunch_start_late_reviewed: bool = False
        lunch_end_late_reviewed: bool = False
        departure_early_reviewed: bool = False
        missing_reviewed: bool = False

        arrival_late_approved: bool = False
        lunch_start_late_approved: bool = False
        lunch_end_late_approved: bool = False
        departure_early_approved: bool = False
        missing_approved: bool = False

        arrival_late_excused: bool = False
        lunch_start_late_excused: bool = False
        lunch_end_late_excused: bool = False
        departure_early_excused: bool = False

        lunch_start_early: bool = False
        lunch_start_early_reviewed: bool = False
        lunch_start_early_approved: bool = False
        lunch_start_early_excused: bool = False
        missing_excused: bool = False

        def get_placeholder(self, field: str, schedule: Optional[WorkSchedule]) -> Optional[time]:
                return _placeholder_time(field, self, schedule)

        @property
        def has_anomaly(self) -> bool:
                return _has_anomaly(self)

        @property
        def current_stage(self) -> str:
                return _current_stage(self)

        @property
        def worked_minutes(self) -> int:
                return _worked_minutes(self)

        def get_predicted_worked_minutes(self, schedule: WorkSchedule, use_expected: bool = True) -> int:
                arr, ls, le, dep = _predicted_times(self, schedule, use_expected)
                return _predicted_minutes(arr, ls, le, dep, schedule.has_lunch_break if schedule else self.has_lunch_break)

        @property
        def is_complete(self) -> bool:
                return _is_complete(self)

        @property
        def is_vacation(self) -> bool:
                return self.status == PontoStatus.DISMISSED and self.manager_notes == MANAGER_NOTES_VACATION

        @property
        def has_location(self) -> bool:
                return bool(re.search(r'-?\d+\.\d+\s*,\s*-?\d+\.\d+', self.location_data or ''))

        @property
        def status_label(self) -> str:
                """Display label; marks an unclosed past day as unknown unless a specific status was set."""
                return _status_label(self)


@dataclass
class CorrectionRequest:
        user_id: int
        ponto_date: date
        stage: str
        proposed_time: time
        status: str = "pending"
        created_at: datetime = field(default_factory=datetime.now)
        request_id: Optional[int] = None


@dataclass
class ClockRequest:
        """A pre-approval request: the employee asks their superior in advance to
        accept a late arrival / early departure, or to justify a full-day absence,
        on a given day, so that when the clock happens the anomaly is auto-excused
        instead of being flagged.

        ``kind`` is either ``atraso`` (a late arrival / early departure, requiring
        ``stage``, ``direction`` and ``proposed_time``) or ``falta`` (a full-day
        absence, where only ``reason`` is required).
        """
        user_id: int
        superior_id: int
        entry_date: date
        kind: str = "atraso"
        stage: Optional[str] = None
        direction: Optional[str] = None
        proposed_time: Optional[time] = None
        reason: Optional[str] = None
        status: str = "pending"
        reviewer_notes: Optional[str] = None
        created_at: datetime = field(default_factory=datetime.now)
        reviewed_at: Optional[datetime] = None
        request_id: Optional[int] = None


@dataclass
class ExtraHoursRequest:
        """A request to approve the positive balance of a closed month.

        Overtime is recorded normally during the month. When the month closes,
        the positive balance (excess) must be approved by a superior before it
        stays in the bank of hours. ``entry_date`` stores the month's last day as
        its reference date, so the balance math can group the request by
        ``(entry_date.year, entry_date.month)``. A rejected request leaves the
        month's excess out of the accumulated balance.
        """
        user_id: int
        superior_id: int
        entry_date: date
        requested_minutes: int
        reason: Optional[str] = None
        status: str = "pending"
        authorized_minutes: Optional[int] = None
        reviewer_notes: Optional[str] = None
        created_at: datetime = field(default_factory=datetime.now)
        reviewed_at: Optional[datetime] = None
        request_id: Optional[int] = None

        @property
        def period_start(self) -> date:
                return date(self.entry_date.year, self.entry_date.month, 1)

        @property
        def period_end(self) -> date:
                return month_bounds(self.entry_date)[1]

        @property
        def period_label(self) -> str:
                return self.entry_date.strftime("%m/%Y")


@dataclass
class UserProfile:
        registration_number: Optional[str] = None
        cpf: Optional[str] = None
        department: Optional[str] = None
        position: Optional[str] = None
        secretariat: Optional[str] = None
        full_name: Optional[str] = None
        start_analysis_date: date = DEFAULT_ANALYSIS_START_DATE
        birth_date: Optional[date] = None

        def is_complete(self) -> bool:
                return all([self.department, self.position, self.secretariat, self.full_name])


@dataclass
class AuditLog:
        user_id: int
        action: str
        target_id: Optional[int]
        timestamp: datetime
        details: Optional[str] = None
        log_id: Optional[int] = None


class User:
        def __init__(
                self,
                email,
                password_hash,
                role,
                user_id=None,
                profile=None,
                work_schedule=None,
                email_notifications_enabled=False,
                password_set=None,
                team_id=None,
                is_active=True,
        ):
                self.user_id = user_id
                self.team_id = team_id
                self.email = email
                self.password_hash = password_hash
                self.is_active = is_active
                self.password_set = password_set if password_set is not None else (bool(password_hash) and password_hash != "!")
                self.role = role
                self.profile = profile or UserProfile()
                self.work_schedule = work_schedule
                self.email_notifications_enabled = email_notifications_enabled
                self.time_entries = []
                self.vacations = []
                self.attestations = []
                self.notifications = []
                self.extra_hours_requests = []

        @property
        def is_profile_complete(self) -> bool:
                return self.profile.is_complete()

        def is_on_vacation(self, target_date: date) -> bool:
                return _on_vacation(self.vacations, self.profile, target_date)

        def is_on_attestation(self, target_date: date) -> bool:
                return any(att.covers(target_date) for att in self.attestations)

        @property
        def is_manager(self) -> bool:
                return self.role in [UserRole.MANAGER, UserRole.ADMIN, UserRole.GESTOR]

        @property
        def is_gestor(self) -> bool:
                return self.role == UserRole.GESTOR

        @property
        def is_admin(self) -> bool:
                return self.role == UserRole.ADMIN

        @property
        def full_name(self) -> str:
                return self.profile.full_name if self.profile else ""

        @property
        def unread_notifications_count(self) -> int:
                return sum(1 for n in self.notifications if not n.is_read)

        @property
        def total_balance(self) -> int:
                return _total_balance(self)


def _find_member(enum_cls, value, transform):
        if not isinstance(value, str):
                return None
        lookup = {transform(member.value): member for member in enum_cls}
        return lookup.get(transform(value))


def _resolve_schedule_type(enum_cls, value):
        if not isinstance(value, str):
                return None
        if value.upper() == "12X36":
                return enum_cls.ROTATION_12X36
        return _find_member(enum_cls, value, str.upper)


def _is_work_day(schedule_type, rotation_start, target_date):
        if schedule_type == ScheduleType.STANDARD:
                return target_date.weekday() < LAST_WORKDAY_WEEKDAY
        if schedule_type == ScheduleType.ROTATION_12X36:
                return _is_rotation_work_day(rotation_start, target_date)
        return True


def _is_rotation_work_day(rotation_start, target_date):
        if not rotation_start:
                return True
        return (target_date - rotation_start).days % ROTATION_CYCLE_DAYS == 0


def _daily_target(schedule, arrival, lunch_start, lunch_end, departure):
        if schedule.has_lunch_break:
                return minutes_between(arrival, lunch_start) + minutes_between(lunch_end, departure)
        return minutes_between(arrival, departure)


def _placeholder_time(field, ponto, schedule):
        if not schedule:
                return None
        if field == "lunch_start" and not ponto.lunch_start:
                return schedule.expected_lunch_start
        if field == "lunch_end" and not ponto.lunch_end:
                return schedule.expected_lunch_end
        if field == "departure" and not ponto.departure:
                return schedule.expected_departure
        return None


def _has_anomaly(ponto):
        if _missing_anomaly(ponto):
                return True
        for flag, reviewed, approved, excused in _ANOMALY_STAGES:
                if _stage_anomaly(ponto, flag, reviewed, approved, excused):
                        return True
        return False


def _missing_anomaly(ponto):
        if ponto.status == PontoStatus.MISSING and not (ponto.missing_reviewed or ponto.missing_approved or ponto.missing_excused):
                return True
        return False


def _stage_anomaly(ponto, flag, reviewed, approved, excused):
        if getattr(ponto, flag) and not (getattr(ponto, reviewed) or getattr(ponto, approved) or getattr(ponto, excused)):
                return True
        return False


def _current_stage(ponto):
        if not ponto.arrival:
                return "Chegada"
        if ponto.has_lunch_break and not ponto.lunch_start:
                return "Saída Almoço"
        if ponto.has_lunch_break and not ponto.lunch_end:
                return "Retorno Almoço"
        if not ponto.departure:
                return "Fim Jornada"
        return "Jornada Completa"


def _worked_minutes(ponto, has_lunch_break=None):
        if has_lunch_break is None:
                has_lunch_break = ponto.has_lunch_break
        if not has_lunch_break:
                return max(0, minutes_between(ponto.arrival, ponto.departure))
        morning = max(0, minutes_between(ponto.arrival, ponto.lunch_start)) if (ponto.arrival and ponto.lunch_start) else 0
        afternoon = max(0, minutes_between(ponto.lunch_end, ponto.departure)) if (ponto.lunch_end and ponto.departure) else 0
        return morning + afternoon


def _predicted_times(ponto, schedule, use_expected):
        if use_expected:
                return schedule.expected_arrival, schedule.expected_lunch_start, schedule.expected_lunch_end, schedule.expected_departure
        return (
                _fallback_time(ponto.arrival, schedule.expected_arrival),
                _fallback_time(ponto.lunch_start, schedule.expected_lunch_start),
                _fallback_time(ponto.lunch_end, schedule.expected_lunch_end),
                _fallback_time(ponto.departure, schedule.expected_departure),
        )


def _fallback_time(value, expected):
        return value or expected


def _predicted_minutes(arr, ls, le, dep, has_lunch_break):
        if not has_lunch_break:
                return minutes_between(arr, dep)
        return minutes_between(arr, ls) + minutes_between(le, dep)


def _is_complete(ponto):
        if ponto.has_lunch_break:
                return all([ponto.arrival, ponto.lunch_start, ponto.lunch_end, ponto.departure])
        return all([ponto.arrival, ponto.departure])


def _status_label(ponto):
        if ponto.status == PontoStatus.ON_TIME and not ponto.is_complete and ponto.entry_date < date.today():
                return "Desconhecido"
        return ponto.status.value


def _on_vacation(vacations, profile, target_date):
        if any(v.start_date <= target_date <= v.end_date for v in vacations):
                return True
        return _is_birthday_vacation(profile, target_date)


def _is_birthday_vacation(profile, target_date: date) -> bool:
        if not profile or not profile.birth_date:
                return False
        if profile.birth_date.month == target_date.month and profile.birth_date.day == target_date.day:
                return True
        return False


def month_bounds(reference: date):
        """Return the first and last calendar day of ``reference``'s month."""
        last_day = calendar.monthrange(reference.year, reference.month)[1]
        return date(reference.year, reference.month, 1), date(reference.year, reference.month, last_day)


def _total_balance(user):
        """Accumulated balance with month-end approval applied.

        Negative months always carry over in full. Positive months only carry the
        approved excess once the month has closed; the current month is shown as
        an open balance until its own closing review.
        """
        if not user.work_schedule:
                return 0
        today = date.today()
        by_month = {}
        for ponto in _countable_entries(user, today):
                key = (ponto.entry_date.year, ponto.entry_date.month)
                by_month[key] = by_month.get(key, 0) + entry_balance_minutes(ponto, user)
        return sum(effective_month_balance(user, year, month, raw, today) for (year, month), raw in by_month.items())


def month_raw_balance(user, year: int, month: int, today: Optional[date] = None) -> int:
        """Sum the raw daily balances of a month, before any approval cap."""
        if not user.work_schedule:
                return 0
        today = today or date.today()
        return sum(
                entry_balance_minutes(ponto, user)
                for ponto in _countable_entries(user, today)
                if ponto.entry_date.year == year and ponto.entry_date.month == month
        )


def entry_balance_minutes(ponto, user) -> int:
        """Raw balance of a single entry (positive overtime included)."""
        target = user.work_schedule.daily_target_minutes()
        return _entry_balance(ponto, target, user.work_schedule)


def approved_extra_minutes_for_month(user, year: int, month: int) -> Optional[int]:
        """Approved excess for a month, or ``None`` when no approval exists."""
        approved = [
                max(0, int(request.authorized_minutes or 0))
                for request in getattr(user, "extra_hours_requests", [])
                if request.status == CORRECTION_STATUS_APPROVED
                and request.entry_date.year == year
                and request.entry_date.month == month
        ]
        return sum(approved) if approved else None


def effective_month_balance(user, year: int, month: int, raw: Optional[int] = None, today: Optional[date] = None) -> int:
        """Apply the month-end rule to a month's raw balance.

        A positive balance is only kept up to the approved minutes after the
        month closes. The current month stays visible as an open balance; a
        negative balance is never capped.
        """
        if raw is None:
                raw = month_raw_balance(user, year, month, today)
        if raw <= 0:
                return raw
        approved = approved_extra_minutes_for_month(user, year, month)
        if approved is not None:
                return min(raw, approved)
        today = today or date.today()
        if (year, month) >= (today.year, today.month):
                return raw
        return 0


def monthly_balance_summary(user, today: Optional[date] = None):
        """Per-month raw/approved/effective balances, newest month first."""
        if not user.work_schedule:
                return []
        today = today or date.today()
        raw_by_month = {}
        for ponto in _countable_entries(user, today):
                key = (ponto.entry_date.year, ponto.entry_date.month)
                raw_by_month[key] = raw_by_month.get(key, 0) + entry_balance_minutes(ponto, user)

        summary = []
        for (year, month), raw in sorted(raw_by_month.items(), reverse=True):
                requests = [
                        request for request in getattr(user, "extra_hours_requests", [])
                        if request.entry_date.year == year and request.entry_date.month == month
                ]
                approved = approved_extra_minutes_for_month(user, year, month)
                latest = max(requests, key=lambda request: request.created_at or datetime.min) if requests else None
                if raw < 0:
                        status = "debit"
                elif raw == 0:
                        status = "neutral"
                elif approved is not None:
                        status = "approved"
                elif latest and latest.status == CORRECTION_STATUS_PENDING:
                        status = "pending"
                elif latest and latest.status == CORRECTION_STATUS_REJECTED:
                        status = "rejected"
                elif (year, month) < (today.year, today.month):
                        status = "unapproved"
                else:
                        status = "open"
                summary.append({
                        "year": year,
                        "month": month,
                        "period_start": date(year, month, 1),
                        "period_end": month_bounds(date(year, month, 1))[1],
                        "raw_minutes": raw,
                        "approved_minutes": approved or 0,
                        "effective_minutes": effective_month_balance(user, year, month, raw, today),
                        "status": status,
                        "request_id": latest.request_id if latest else None,
                })
        return summary


def _countable_entries(user, today):
        """Return time entries that contribute to the balance up to (but excluding) today."""
        analysis_start = user.profile.start_analysis_date if user.profile else None
        return [p for p in user.time_entries if _counts_toward_balance(p, analysis_start, user.work_schedule, today)]


def _counts_toward_balance(ponto, analysis_start, schedule, today: date) -> bool:
        if ponto.entry_date >= today:
                return False
        if analysis_start and ponto.entry_date < analysis_start:
                return False
        return schedule.is_work_day(ponto.entry_date)


def _entry_balance(ponto, target_minutes: int, schedule) -> int:
        if ponto.status in (PontoStatus.MISSING, PontoStatus.REJECTED):
                return _missing_balance(ponto, target_minutes)
        if ponto.status in (PontoStatus.DISMISSED, PontoStatus.JUSTIFIED):
                if ponto.excused_minutes:
                        return _worked_minutes_for_balance(ponto, schedule) + ponto.excused_minutes - target_minutes
                return 0
        return _worked_for_balance(ponto, schedule) - target_minutes


def _missing_balance(ponto, target_minutes):
        if ponto.status == PontoStatus.MISSING and (ponto.missing_approved or ponto.missing_excused):
                return 0
        return -target_minutes


def _worked_for_balance(ponto, schedule):
        if _has_approved_anomaly(ponto):
                return _neutralized_worked_minutes(ponto, schedule)
        return _worked_minutes_for_balance(ponto, schedule)


def _has_lunch_for_balance(ponto, schedule) -> bool:
        return schedule.has_lunch_break if schedule else ponto.has_lunch_break


def _worked_minutes_for_balance(ponto, schedule):
        return _worked_minutes(ponto, _has_lunch_for_balance(ponto, schedule))


def _neutralized_worked_minutes(ponto, schedule):
        arrival = _neutralized_time(ponto.arrival, schedule.expected_arrival, ponto.arrival_late_approved or ponto.arrival_late_excused)
        lunch_start = _neutralized_time(ponto.lunch_start, schedule.expected_lunch_start, ((ponto.lunch_start_late_approved or ponto.lunch_start_late_excused) or (ponto.lunch_start_early_approved or ponto.lunch_start_early_excused)) and schedule.expected_lunch_start is not None)
        lunch_end = _neutralized_time(ponto.lunch_end, schedule.expected_lunch_end, (ponto.lunch_end_late_approved or ponto.lunch_end_late_excused) and schedule.expected_lunch_end is not None)
        departure = _neutralized_time(ponto.departure, schedule.expected_departure, ponto.departure_early_approved or ponto.departure_early_excused)
        # A neutralized clock must never create an impossible timeline (e.g. a lunch
        # return earlier than the clocked lunch out); otherwise it fabricates hours.
        # Whenever a neutralization would break the order, fall back to the real clock.
        if lunch_start and arrival and lunch_start < arrival:
                lunch_start = ponto.lunch_start
        if lunch_end and lunch_start and lunch_end < lunch_start:
                lunch_end = ponto.lunch_end
        if departure and lunch_end and departure < lunch_end:
                departure = ponto.departure
        return _predicted_minutes(arrival, lunch_start, lunch_end, departure, _has_lunch_for_balance(ponto, schedule))


def _neutralized_time(actual, expected, neutralize):
        if neutralize:
                return expected
        return actual


def _has_approved_anomaly(ponto) -> bool:
        flags = [
                ponto.arrival_late_approved,
                ponto.lunch_start_late_approved,
                ponto.lunch_end_late_approved,
                ponto.departure_early_approved,
                ponto.lunch_start_early_approved,
                ponto.arrival_late_excused,
                ponto.lunch_start_late_excused,
                ponto.lunch_end_late_excused,
                ponto.departure_early_excused,
                ponto.lunch_start_early_excused,
        ]
        return any(flags)
