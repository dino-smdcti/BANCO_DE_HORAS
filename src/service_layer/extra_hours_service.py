"""Extra-hours authorization workflow.

Clock-outs after the scheduled departure are always allowed, but the extra time
only becomes positive balance when a manager authorizes it. Employees can request
authorization for a day; managers can approve/reject the request or grant an
authorization directly. The effective per-day amount lives in
``DailyPonto.authorized_extra_minutes`` so the balance math has a single source.
"""
from datetime import datetime
from typing import List, Optional

from sqlalchemy import func, select

from src.config import (
        CORRECTION_STATUS_APPROVED,
        CORRECTION_STATUS_PENDING,
        CORRECTION_STATUS_REJECTED,
        EXTRA_HOURS_MAX_MINUTES,
)
from src.domain.model import ExtraHoursRequest, UserRole
from src.service_layer.attendance_helpers import _ponto_for, _require_user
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


def create_extra_hours_request(
        uow: AbstractUnitOfWork,
        user_id: int,
        entry_date,
        requested_minutes,
        reason: Optional[str] = None,
) -> ExtraHoursRequest:
        with uow:
                user = _require_user(uow, user_id)
                if user.role == UserRole.ADMIN:
                        raise ValueError("O secretário não registra ponto.")
                if not entry_date:
                        raise ValueError("Informe a data das horas extras.")
                minutes = _validate_minutes(requested_minutes)
                reason = (reason or "").strip()
                if not reason:
                        raise ValueError("Explique o motivo das horas extras.")
                superior_id = get_superior_id(uow, user_id)
                if not superior_id:
                        raise ValueError("Nenhum superior foi encontrado para este usuário.")
                pending = uow.session.execute(
                        select(ExtraHoursRequest).where(
                                ExtraHoursRequest.user_id == user_id,
                                ExtraHoursRequest.entry_date == entry_date,
                                ExtraHoursRequest.status == CORRECTION_STATUS_PENDING,
                        )
                ).scalars().first()
                if pending:
                        raise ValueError("Já existe uma solicitação pendente para este dia.")
                request = ExtraHoursRequest(
                        user_id=user_id,
                        superior_id=superior_id,
                        entry_date=entry_date,
                        requested_minutes=minutes,
                        reason=reason,
                )
                uow.session.add(request)
                log_action(
                        uow,
                        user_id,
                        "SUBMIT_EXTRA_HOURS_REQUEST",
                        target_id=superior_id,
                        details=f"Data: {entry_date}, Minutos: {minutes}",
                )
                return request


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

                if approved:
                        request.status = CORRECTION_STATUS_APPROVED
                        request.authorized_minutes = request.requested_minutes
                        _sync_ponto_authorization(uow, request.user_id, request.entry_date)
                        add_notification(
                                uow,
                                request.user_id,
                                f"Suas horas extras de {request.entry_date} foram APROVADAS ({request.requested_minutes} min).",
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
                                f"Suas horas extras de {request.entry_date} foram REJEITADAS. Motivo: {notes}",
                        )
                request.reviewed_at = datetime.now()
                log_action(
                        uow,
                        superior_id,
                        "REVIEW_EXTRA_HOURS_REQUEST",
                        target_id=request.user_id,
                        details=f"ID: {request_id}, Aprovado: {approved}",
                )


def authorize_extra_hours(
        uow: AbstractUnitOfWork,
        manager_id: int,
        employee_id: int,
        entry_date,
        minutes,
        reason: Optional[str] = None,
) -> ExtraHoursRequest:
        """Manager-granted authorization, persisted as an approved request."""
        with uow:
                ensure_manager(uow, manager_id)
                ensure_not_self(uow, manager_id, employee_id)
                ensure_managed_user(uow, manager_id, employee_id)
                if not entry_date:
                        raise ValueError("Informe a data das horas extras.")
                value = _validate_minutes(minutes)
                request = ExtraHoursRequest(
                        user_id=employee_id,
                        superior_id=manager_id,
                        entry_date=entry_date,
                        requested_minutes=value,
                        authorized_minutes=value,
                        reason=(reason or "").strip() or "Autorização direta do gestor.",
                        status=CORRECTION_STATUS_APPROVED,
                        reviewed_at=datetime.now(),
                )
                uow.session.add(request)
                _sync_ponto_authorization(uow, employee_id, entry_date)
                add_notification(
                        uow,
                        employee_id,
                        f"O gestor autorizou {value} min de horas extras em {entry_date}.",
                )
                log_action(
                        uow,
                        manager_id,
                        "AUTHORIZE_EXTRA_HOURS",
                        target_id=employee_id,
                        details=f"Data: {entry_date}, Minutos: {value}",
                )
                return request


def approved_extra_minutes(uow: AbstractUnitOfWork, user_id: int, entry_date) -> int:
        total = uow.session.execute(
                select(func.coalesce(func.sum(ExtraHoursRequest.authorized_minutes), 0)).where(
                        ExtraHoursRequest.user_id == user_id,
                        ExtraHoursRequest.entry_date == entry_date,
                        ExtraHoursRequest.status == CORRECTION_STATUS_APPROVED,
                )
        ).scalar()
        return max(0, int(total or 0))


def _sync_ponto_authorization(uow: AbstractUnitOfWork, user_id: int, entry_date) -> None:
        user = uow.users.get_user_by_id(user_id)
        if not user:
                return
        ponto = _ponto_for(user, entry_date)
        if not ponto:
                return
        ponto.authorized_extra_minutes = approved_extra_minutes(uow, user_id, entry_date)


def apply_approved_extra_hours(uow: AbstractUnitOfWork, user, entry_date) -> None:
        """Copy the approved request total onto the day's ponto at clock-out."""
        ponto = _ponto_for(user, entry_date)
        if not ponto:
                return
        total = approved_extra_minutes(uow, user.user_id, entry_date)
        if total > (ponto.authorized_extra_minutes or 0):
                ponto.authorized_extra_minutes = total
