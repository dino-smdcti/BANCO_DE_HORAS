"""Month-end extra-hours approval workflow.

Overtime is recorded normally and clock-outs after the scheduled departure are
always accepted. When a month closes, its positive net balance (the excess) must
be approved by a superior before it is carried in the bank of hours. Negative
months always carry over in full, and an unapproved excess is discarded.

``ExtraHoursRequest.entry_date`` stores the month's last day as a reference
date; the balance math groups requests by year/month, so one request represents
the closing balance of a whole month.
"""
from datetime import date, datetime
from typing import List, Optional

from sqlalchemy import func, select

from src.config import (
        CORRECTION_STATUS_APPROVED,
        CORRECTION_STATUS_PENDING,
        CORRECTION_STATUS_REJECTED,
        EXTRA_HOURS_MAX_MINUTES,
        MONTH_FORMAT,
)
from src.domain.model import (
        ExtraHoursRequest,
        UserRole,
        month_bounds,
        month_raw_balance,
        monthly_balance_summary,
)
from src.service_layer.attendance_helpers import _require_user
from src.service_layer.audit import log_action
from src.service_layer.clock_request_service import get_superior_id
from src.service_layer.notifications import add_notification
from src.service_layer.permissions import ensure_managed_user, ensure_manager, ensure_not_self
from src.service_layer.unit_of_work import AbstractUnitOfWork


def _validate_minutes(minutes) -> int:
        try:
                value = int(minutes)
        except (TypeError, ValueError):
                raise ValueError("Informe a quantidade de horas extras.")
        if value <= 0:
                raise ValueError("A quantidade de horas extras deve ser maior que zero.")
        if value > EXTRA_HOURS_MAX_MINUTES:
                raise ValueError("Quantidade de horas extras inválida.")
        return value


def _normalize_period(period) -> date:
        """Return the first day of the requested month."""
        if isinstance(period, datetime):
                period = period.date()
        if isinstance(period, str):
                try:
                        period = datetime.strptime(period, MONTH_FORMAT).date()
                except ValueError:
                        raise ValueError("Informe um mês válido.")
        if not period:
                raise ValueError("Informe o mês de referência.")
        return month_bounds(period)[0]


def _month_label(period: date) -> str:
        return period.strftime("%m/%Y")


def _month_requests(uow: AbstractUnitOfWork, user_id: int, period: date) -> List[ExtraHoursRequest]:
        start, end = month_bounds(period)
        return uow.session.execute(
                select(ExtraHoursRequest)
                .where(
                        ExtraHoursRequest.user_id == user_id,
                        ExtraHoursRequest.entry_date >= start,
                        ExtraHoursRequest.entry_date <= end,
                )
                .order_by(ExtraHoursRequest.created_at.desc())
        ).scalars().all()


def create_extra_hours_request(
        uow: AbstractUnitOfWork,
        user_id: int,
        period,
        reason: Optional[str] = None,
) -> ExtraHoursRequest:
        """Request approval for a closed month's positive balance.

        The amount is always computed from the employee's own entries, never
        typed by the employee, so a request cannot claim more than the month's
        actual excess.
        """
        with uow:
                user = _require_user(uow, user_id)
                if user.role == UserRole.ADMIN:
                        raise ValueError("O secretário não registra ponto.")
                period_start = _normalize_period(period)
                period_end = month_bounds(period_start)[1]
                today = date.today()
                if period_end >= today:
                        raise ValueError("Só é possível solicitar a aprovação depois do fechamento do mês.")
                raw = month_raw_balance(user, period_start.year, period_start.month, today)
                if raw <= 0:
                        raise ValueError("Este mês não possui saldo positivo de horas extras para aprovar.")
                reason = (reason or "").strip()
                if not reason:
                        raise ValueError("Explique o motivo do saldo de horas extras.")
                existing = _month_requests(uow, user_id, period_start)
                if any(request.status in (CORRECTION_STATUS_PENDING, CORRECTION_STATUS_APPROVED) for request in existing):
                        raise ValueError("Já existe uma solicitação ou aprovação para este mês.")
                superior_id = get_superior_id(uow, user_id)
                if not superior_id:
                        raise ValueError("Nenhum superior foi encontrado para este usuário.")
                request = ExtraHoursRequest(
                        user_id=user_id,
                        superior_id=superior_id,
                        entry_date=period_end,
                        requested_minutes=raw,
                        reason=reason,
                )
                uow.session.add(request)
                log_action(
                        uow,
                        user_id,
                        "SUBMIT_EXTRA_HOURS_REQUEST",
                        target_id=superior_id,
                        details=f"Mês: {_month_label(period_start)}, Minutos: {raw}",
                )
                return request


def ensure_month_end_requests(uow: AbstractUnitOfWork, user_id: Optional[int] = None) -> List[ExtraHoursRequest]:
        """Create pending reviews for closed months with unapproved excess.

        This keeps the workflow moving without a scheduler: as soon as an
        employee (or a manager opening the panel) touches the month after it
        closes, the excess is queued for the superior's decision.
        """
        with uow:
                if user_id is not None:
                        users = [_require_user(uow, user_id)]
                else:
                        from src.service_layer.metrics_service import list_clocking_users
                        users = list_clocking_users(uow)
                today = date.today()
                created = []
                for user in users:
                        for row in monthly_balance_summary(user, today):
                                if row["status"] != "unapproved":
                                        continue
                                superior_id = get_superior_id(uow, user.user_id)
                                if not superior_id:
                                        continue
                                request = ExtraHoursRequest(
                                        user_id=user.user_id,
                                        superior_id=superior_id,
                                        entry_date=row["period_end"],
                                        requested_minutes=row["raw_minutes"],
                                        reason="Fechamento mensal automático do banco de horas.",
                                )
                                user.extra_hours_requests.append(request)
                                add_notification(
                                        uow,
                                        user.user_id,
                                        f"Seu saldo positivo de {row['month']:02d}/{row['year']} foi enviado para aprovação.",
                                )
                                log_action(
                                        uow,
                                        user.user_id,
                                        "SUBMIT_EXTRA_HOURS_REQUEST",
                                        target_id=superior_id,
                                        details=f"Mês: {row['month']:02d}/{row['year']}, Minutos: {row['raw_minutes']}",
                                )
                                created.append(request)
                return created


def list_extra_hours_for_superior(uow: AbstractUnitOfWork, superior_id: int) -> List[ExtraHoursRequest]:
        with uow:
                return uow.session.execute(
                        select(ExtraHoursRequest)
                        .where(ExtraHoursRequest.superior_id == superior_id)
                        .order_by(ExtraHoursRequest.created_at.desc())
                ).scalars().all()


def list_extra_hours_for_user(uow: AbstractUnitOfWork, user_id: int) -> List[ExtraHoursRequest]:
        with uow:
                return uow.session.execute(
                        select(ExtraHoursRequest)
                        .where(ExtraHoursRequest.user_id == user_id)
                        .order_by(ExtraHoursRequest.created_at.desc())
                ).scalars().all()


def list_all_extra_hours(uow: AbstractUnitOfWork) -> List[ExtraHoursRequest]:
        with uow:
                return uow.session.execute(
                        select(ExtraHoursRequest).order_by(ExtraHoursRequest.created_at.desc())
                ).scalars().all()


def list_pending_extra_hours(uow: AbstractUnitOfWork, manager_id: int) -> List[ExtraHoursRequest]:
        with uow:
                manager = ensure_manager(uow, manager_id)
                requests = uow.session.execute(
                        select(ExtraHoursRequest).where(ExtraHoursRequest.status == CORRECTION_STATUS_PENDING)
                ).scalars().all()
                if manager.role in (UserRole.ADMIN, UserRole.GESTOR):
                        return requests
                team_ids = set(uow.users.list_user_ids_by_team(manager.team_id)) if manager.team_id else set()
                return [
                        request
                        for request in requests
                        if request.superior_id == manager_id or request.user_id in team_ids
                ]


def review_extra_hours_request(
        uow: AbstractUnitOfWork,
        superior_id: int,
        request_id: int,
        approved: bool,
        reviewer_notes: Optional[str] = None,
) -> None:
        with uow:
                request = uow.session.execute(
                        select(ExtraHoursRequest).where(ExtraHoursRequest.request_id == request_id)
                ).scalar_one_or_none()
                if not request:
                        raise ValueError("Solicitação não encontrada.")
                if request.superior_id != superior_id:
                        raise PermissionError("Você não pode revisar esta solicitação.")
                if request.status != CORRECTION_STATUS_PENDING:
                        raise ValueError("Esta solicitação já foi processada.")

                user = _require_user(uow, request.user_id)
                period_start = month_bounds(request.entry_date)[0]
                label = _month_label(period_start)

                if approved:
                        raw = month_raw_balance(user, period_start.year, period_start.month)
                        if raw <= 0:
                                raise ValueError("Este mês não possui mais saldo positivo para aprovar.")
                        request.status = CORRECTION_STATUS_APPROVED
                        request.authorized_minutes = min(max(0, request.requested_minutes), raw)
                        add_notification(
                                uow,
                                request.user_id,
                                f"Seu saldo de horas extras de {label} foi APROVADO ({request.authorized_minutes} min).",
                        )
                else:
                        notes = (reviewer_notes or "").strip()
                        if not notes:
                                raise ValueError("É obrigatório informar o motivo da rejeição.")
                        request.status = CORRECTION_STATUS_REJECTED
                        request.reviewer_notes = notes
                        add_notification(
                                uow,
                                request.user_id,
                                f"Seu saldo de horas extras de {label} foi REJEITADO. Motivo: {notes}",
                        )
                request.reviewed_at = datetime.now()
                log_action(
                        uow,
                        superior_id,
                        "REVIEW_EXTRA_HOURS_REQUEST",
                        target_id=request.user_id,
                        details=f"ID: {request_id}, Mês: {label}, Aprovado: {approved}",
                )


def authorize_extra_hours(
        uow: AbstractUnitOfWork,
        manager_id: int,
        employee_id: int,
        period,
        minutes=None,
        reason: Optional[str] = None,
) -> ExtraHoursRequest:
        """Manager-granted monthly approval, persisted as an approved request.

        When ``minutes`` is omitted the whole positive balance of the month is
        authorized. An existing pending request for the same month is reused so
        the review queue stays consistent.
        """
        with uow:
                ensure_manager(uow, manager_id)
                ensure_not_self(uow, manager_id, employee_id)
                ensure_managed_user(uow, manager_id, employee_id)
                period_start = _normalize_period(period)
                period_end = month_bounds(period_start)[1]
                if period_end >= date.today():
                        raise ValueError("Só é possível autorizar depois do fechamento do mês.")
                user = _require_user(uow, employee_id)
                raw = month_raw_balance(user, period_start.year, period_start.month)
                if raw <= 0:
                        raise ValueError("Este mês não possui saldo positivo de horas extras para autorizar.")
                value = raw if minutes in (None, "") else _validate_minutes(minutes)
                value = min(value, raw)
                existing = _month_requests(uow, employee_id, period_start)
                request = next(
                        (item for item in existing if item.status == CORRECTION_STATUS_APPROVED),
                        None,
                ) or next(
                        (item for item in existing if item.status == CORRECTION_STATUS_PENDING),
                        None,
                )
                if request is None:
                        request = ExtraHoursRequest(
                                user_id=employee_id,
                                superior_id=manager_id,
                                entry_date=period_end,
                                requested_minutes=raw,
                                authorized_minutes=value,
                                reason=(reason or "").strip() or "Autorização direta do gestor.",
                                status=CORRECTION_STATUS_APPROVED,
                                reviewed_at=datetime.now(),
                        )
                        uow.session.add(request)
                else:
                        request.entry_date = period_end
                        request.requested_minutes = raw
                        request.authorized_minutes = value
                        request.status = CORRECTION_STATUS_APPROVED
                        request.reviewed_at = datetime.now()
                        if reason and reason.strip():
                                request.reviewer_notes = reason.strip()
                add_notification(
                        uow,
                        employee_id,
                        f"O gestor autorizou {value} min de horas extras no fechamento de {_month_label(period_start)}.",
                )
                log_action(
                        uow,
                        manager_id,
                        "AUTHORIZE_EXTRA_HOURS",
                        target_id=employee_id,
                        details=f"Mês: {_month_label(period_start)}, Minutos: {value}",
                )
                return request


def approved_extra_minutes(uow: AbstractUnitOfWork, user_id: int, entry_date) -> int:
        """Approved excess for the month that contains ``entry_date``."""
        start, end = month_bounds(entry_date)
        total = uow.session.execute(
                select(func.coalesce(func.sum(ExtraHoursRequest.authorized_minutes), 0)).where(
                        ExtraHoursRequest.user_id == user_id,
                        ExtraHoursRequest.entry_date >= start,
                        ExtraHoursRequest.entry_date <= end,
                        ExtraHoursRequest.status == CORRECTION_STATUS_APPROVED,
                )
        ).scalar()
        return max(0, int(total or 0))
