"""Pre-approval clock requests.

An employee asks their superior in advance to accept a late arrival / early
departure (or another clock stage) on a specific day. Once approved, the clock
service auto-excuses the corresponding anomaly instead of flagging it, so the
employee does not need to justify afterwards.
"""
from datetime import datetime
from typing import List, Optional

from sqlalchemy import select

from src.domain.model import ClockRequest, PontoStatus, User, UserRole
from src.service_layer.audit import log_action
from src.service_layer.notifications import add_notification
from src.service_layer.unit_of_work import AbstractUnitOfWork
from src.config import (
        CLOCK_REQUEST_KIND_ATRASO,
        CLOCK_REQUEST_KIND_FALTA,
        CORRECTION_STATUS_APPROVED,
        CORRECTION_STATUS_PENDING,
        CORRECTION_STATUS_REJECTED,
        STAGE_ARRIVAL,
        STAGE_DEPARTURE,
        STAGE_LUNCH_END,
        STAGE_LUNCH_START,
)

_VALID_STAGES = (STAGE_ARRIVAL, STAGE_LUNCH_START, STAGE_LUNCH_END, STAGE_DEPARTURE)


def get_superior_id(uow: AbstractUnitOfWork, user_id: int) -> Optional[int]:
        """Resolve the employee's superior (team lead) or a manager's admin."""
        user = uow.users.get_user_by_id(user_id)
        if not user:
                return None
        if user.role == UserRole.EMPLOYEE:
                if not user.team_id:
                        return None
                team = uow.users.get_team_by_id(user.team_id)
                return team.lead_user_id if team else None
        if user.role in (UserRole.MANAGER, UserRole.GESTOR):
                admin = uow.session.execute(
                        select(User).where(User.role == UserRole.ADMIN).order_by(User.user_id)
                ).scalars().first()
                return admin.user_id if admin else None
        return None


def create_clock_request(
        uow: AbstractUnitOfWork,
        user_id: int,
        entry_date,
        stage: Optional[str] = None,
        direction: Optional[str] = None,
        proposed_time=None,
        reason: Optional[str] = None,
        kind: str = None,
) -> ClockRequest:
        with uow:
                user = uow.users.get_user_by_id(user_id)
                if not user:
                        raise ValueError("Usuário não encontrado.")
                if user.role == UserRole.ADMIN:
                        raise ValueError("O secretário não precisa solicitar justificativa de ponto.")
                kind = kind or CLOCK_REQUEST_KIND_ATRASO
                if kind not in (CLOCK_REQUEST_KIND_FALTA, CLOCK_REQUEST_KIND_ATRASO):
                        raise ValueError("Tipo de justificativa inválido.")
                if kind == CLOCK_REQUEST_KIND_ATRASO:
                        if stage not in _VALID_STAGES:
                                raise ValueError("Estágio inválido.")
                        if direction not in ("later", "earlier"):
                                raise ValueError("Direção inválida.")
                        if not proposed_time:
                                raise ValueError("Informe o horário proposto.")
                else:
                        stage = None
                        direction = None
                        proposed_time = None
                superior_id = get_superior_id(uow, user_id)
                if not superior_id:
                        raise ValueError("Nenhum superior foi encontrado para este usuário.")
                request = ClockRequest(
                        user_id=user_id,
                        superior_id=superior_id,
                        entry_date=entry_date,
                        kind=kind,
                        stage=stage,
                        direction=direction,
                        proposed_time=proposed_time,
                        reason=reason,
                )
                uow.session.add(request)
                log_action(uow, user_id, "SUBMIT_CLOCK_REQUEST", target_id=superior_id, details=f"Data: {entry_date}, Tipo: {kind}, Estágio: {stage}, Direção: {direction}")
                return request


def list_clock_requests_for_superior(uow: AbstractUnitOfWork, superior_id: int) -> List[ClockRequest]:
        with uow:
                return uow.session.execute(
                        select(ClockRequest)
                        .where(ClockRequest.superior_id == superior_id)
                        .order_by(ClockRequest.created_at.desc())
                ).scalars().all()


def list_clock_requests_for_user(uow: AbstractUnitOfWork, user_id: int) -> List[ClockRequest]:
        with uow:
                return uow.session.execute(
                        select(ClockRequest)
                        .where(ClockRequest.user_id == user_id)
                        .order_by(ClockRequest.created_at.desc())
                ).scalars().all()


def list_all_clock_requests(uow: AbstractUnitOfWork) -> List[ClockRequest]:
        with uow:
                return uow.session.execute(
                        select(ClockRequest).order_by(ClockRequest.created_at.desc())
                ).scalars().all()


def review_clock_request(
        uow: AbstractUnitOfWork,
        superior_id: int,
        request_id: int,
        approved: bool,
        reviewer_notes: Optional[str] = None,
) -> None:
        with uow:
                request = uow.session.execute(
                        select(ClockRequest).where(ClockRequest.request_id == request_id)
                ).scalar_one_or_none()
                if not request:
                        raise ValueError("Solicitação não encontrada.")
                if request.superior_id != superior_id:
                        raise PermissionError("Você não pode revisar esta solicitação.")
                if request.status != CORRECTION_STATUS_PENDING:
                        raise ValueError("Esta solicitação já foi processada.")

                if approved:
                        request.status = CORRECTION_STATUS_APPROVED
                        if request.kind == CLOCK_REQUEST_KIND_FALTA:
                                _justify_existing_ponto(uow, request)
                                add_notification(uow, request.user_id, f"Sua justificativa de falta para {request.entry_date} foi APROVADA.")
                        else:
                                _excuse_existing_anomaly(uow, request)
                                add_notification(uow, request.user_id, f"Sua justificativa de atraso para {request.entry_date} foi APROVADA.")
                else:
                        if not reviewer_notes:
                                raise ValueError("É obrigatório informar o motivo da rejeição.")
                        request.status = CORRECTION_STATUS_REJECTED
                        request.reviewer_notes = reviewer_notes
                        label = "falta" if request.kind == CLOCK_REQUEST_KIND_FALTA else "atraso"
                        add_notification(uow, request.user_id, f"Sua justificativa de {label} para {request.entry_date} foi REJEITADA. Motivo: {reviewer_notes}")
                request.reviewed_at = datetime.now()
                log_action(uow, superior_id, "REVIEW_CLOCK_REQUEST", target_id=request.user_id, details=f"ID: {request_id}, Aprovado: {approved}")


def _justify_existing_ponto(uow: AbstractUnitOfWork, request: ClockRequest) -> None:
        """When a full-day absence is approved, excuse the day if it was flagged.

        The absence is normally created by ``process_daily_absences`` before the
        superior reviews the advance justification. Marking it as justified keeps
        it out of the Faltas panel and zeroes the day's balance impact.
        """
        user = uow.users.get_user_by_id(request.user_id)
        if not user:
                return
        ponto = next((p for p in user.time_entries if p.entry_date == request.entry_date), None)
        if not ponto or ponto.status in (PontoStatus.DISMISSED, PontoStatus.CORRECTED):
                return
        if ponto.is_complete and not ponto.has_anomaly:
                return
        ponto.status = PontoStatus.JUSTIFIED
        if not ponto.justification:
                ponto.justification = request.reason or "Falta justificada antecipadamente."


# Latency flags (flag, reviewed, approved) excused when a lateness request is
# approved after the clock was already registered. ``lunch_start`` covers both
# the late and early variants, mirroring the clock-time auto-excuse.
_ATRASO_ANOMALY_FLAGS = {
        STAGE_ARRIVAL: (
                ("arrival_late", "arrival_late_reviewed", "arrival_late_approved"),
        ),
        STAGE_LUNCH_START: (
                ("lunch_start_late", "lunch_start_late_reviewed", "lunch_start_late_approved"),
                ("lunch_start_early", "lunch_start_early_reviewed", "lunch_start_early_approved"),
        ),
        STAGE_LUNCH_END: (
                ("lunch_end_late", "lunch_end_late_reviewed", "lunch_end_late_approved"),
        ),
        STAGE_DEPARTURE: (
                ("departure_early", "departure_early_reviewed", "departure_early_approved"),
        ),
}


def _excuse_existing_anomaly(uow: AbstractUnitOfWork, request: ClockRequest) -> None:
        """Excuse a lateness anomaly that was already flagged before the approval.

        The clock-time path auto-excuses pre-approved requests. When the superior
        approves after the employee clocked, the anomaly already exists, so mirror
        the manual anomaly approval: mark it reviewed and approved.
        """
        user = uow.users.get_user_by_id(request.user_id)
        if not user:
                return
        ponto = next((p for p in user.time_entries if p.entry_date == request.entry_date), None)
        if not ponto or ponto.status in (PontoStatus.DISMISSED, PontoStatus.CORRECTED):
                return
        for flag, reviewed, approved in _ATRASO_ANOMALY_FLAGS.get(request.stage, ()):
                if getattr(ponto, flag):
                        setattr(ponto, reviewed, True)
                        setattr(ponto, approved, True)


def has_approved_clock_request(uow: AbstractUnitOfWork, user_id: int, entry_date, stage: str) -> bool:
        request = uow.session.execute(
                select(ClockRequest).where(
                        ClockRequest.user_id == user_id,
                        ClockRequest.entry_date == entry_date,
                        ClockRequest.stage == stage,
                        ClockRequest.status == CORRECTION_STATUS_APPROVED,
                )
        ).scalars().first()
        return request is not None
