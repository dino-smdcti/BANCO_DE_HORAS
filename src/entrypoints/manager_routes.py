from collections import namedtuple
from datetime import date

from flask import flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import select

from src.domain.model import JourneyType, PontoStatus, UserProfile, UserRole, monthly_balance_summary
from src.entrypoints import flask_app
from src.entrypoints.decorators import handle_errors, manager_required, role_required
from src.entrypoints.forms import JourneyTypeForm, ProfileForm, RegisterForm, WorkScheduleForm
from src.entrypoints.web_helpers import (
        INVALID_DATE,
        flash_redirect,
        is_management_role,
        new_uow,
        parse_date,
        parse_date_arg,
        parse_month_arg,
        parse_time,
        redirect_to_employee_logs,
)
from src.service_layer import services, token_service
from src.service_layer.audit import log_action
from src.config import (
        ADMIN_ROLES,
        DATE_FORMAT,
        INVITE_TOKEN_MAX_AGE,
        PASSWORD_RESET_TOKEN_MAX_AGE,
        ROLE_ADMIN,
        ROLE_EMPLOYEE,
        ROLE_GESTOR,
        ROLE_MANAGER,
        TIME_FORMAT,
        TOKEN_KIND_INVITE,
        TOKEN_KIND_RESET,
)

_ScheduleValues = namedtuple("_ScheduleValues", ["arrival", "lunch_start", "lunch_end", "departure", "tolerance", "has_lunch_break", "schedule_type"])


def _managed_employee_guard(uow, employee_id):
        """Return a redirect when the current user cannot reach ``employee_id``, else ``None``.

        Admin and gestor span all teams; a manager is limited to their own team
        (a team-less manager manages nobody).
        """
        try:
                with uow:
                        services.ensure_managed_user(uow, int(current_user.id), employee_id)
                return None
        except PermissionError as error:
                flash(str(error), "danger")
                return redirect(url_for("dashboard"))


def register_routes(app):
        app.add_url_rule("/register", "register", register, methods=["GET", "POST"])
        app.add_url_rule("/manager/edit-employee/<int:employee_id>", "edit_employee", edit_employee, methods=["GET", "POST"])
        app.add_url_rule("/manager/promote/<int:user_id>", "promote_user", promote_user, methods=["POST"])
        app.add_url_rule("/manager/change-role/<int:user_id>", "change_user_role", change_user_role, methods=["POST"])
        app.add_url_rule("/manager/demote/<int:user_id>", "demote_user", demote_user, methods=["POST"])
        app.add_url_rule("/manager/archive-justification/<int:employee_id>/<string:entry_date>", "archive_justification", archive_justification, methods=["POST"])
        app.add_url_rule("/manager/review-justification/<int:employee_id>/<string:entry_date>", "review_justification", review_justification, methods=["POST"])
        app.add_url_rule("/clock-requests", "clock_requests_panel", clock_requests_panel)
        app.add_url_rule("/clock-request/<int:request_id>/review", "review_clock_request", review_clock_request_route, methods=["POST"])
        app.add_url_rule("/extra-hours", "extra_hours_panel", extra_hours_panel)
        app.add_url_rule("/extra-hours/<int:request_id>/review", "review_extra_hours", review_extra_hours_route, methods=["POST"])
        app.add_url_rule("/manager/authorize-extra-hours/<int:employee_id>", "authorize_extra_hours", authorize_extra_hours_route, methods=["POST"])
        app.add_url_rule("/manager/archived-justifications", "archived_justifications", archived_justifications)
        app.add_url_rule("/manager/archive-justification-action/<int:employee_id>/<string:entry_date>", "archive_justification_action", archive_justification_action, methods=["POST"])
        app.add_url_rule("/management", "management_panel", management_panel)
        app.add_url_rule("/admin/update-user-analysis-date/<int:employee_id>", "update_user_analysis_date", update_user_analysis_date, methods=["POST"])
        app.add_url_rule("/manager/review-correction/<int:request_id>/<string:action>", "review_correction", review_correction, methods=["POST"])
        app.add_url_rule("/manager/view-logs/<int:employee_id>", "view_employee_logs", view_employee_logs)
        app.add_url_rule("/manager/bulk-fix-ponto/<int:employee_id>", "bulk_fix_ponto", bulk_fix_ponto, methods=["POST"])
        app.add_url_rule("/manager/add-vacation/<int:employee_id>", "add_vacation", add_vacation, methods=["POST"])
        app.add_url_rule("/manager/add-attestation/<int:employee_id>", "add_attestation", add_attestation, methods=["POST"])
        app.add_url_rule("/manager/remove-attestation-day/<int:employee_id>/<string:entry_date>", "remove_attestation_day", remove_attestation_day, methods=["POST"])
        app.add_url_rule("/manager/remove-vacation-day/<int:employee_id>/<string:entry_date>", "remove_vacation_day", remove_vacation_day, methods=["POST"])
        app.add_url_rule("/manager/remove-missing-excuse/<int:employee_id>/<string:entry_date>", "remove_missing_excuse", remove_missing_excuse, methods=["POST"])
        app.add_url_rule("/manager/add-holiday", "add_holiday", add_holiday, methods=["POST"])
        app.add_url_rule("/manager/add-facultativo", "add_facultativo", add_facultativo, methods=["POST"])
        app.add_url_rule("/manager/delete-user/<int:user_id>", "delete_user", delete_user, methods=["POST"])
        app.add_url_rule("/manager/reset-user-password/<int:user_id>", "reset_user_password", reset_user_password, methods=["POST"])
        app.add_url_rule("/manager/set-schedule/<int:employee_id>", "set_schedule", set_schedule, methods=["GET", "POST"])
        app.add_url_rule("/manager/journey-types", "manage_journeys", manage_journeys, methods=["GET", "POST"])
        app.add_url_rule("/manager/get-journey/<int:journey_id>", "get_journey_json", get_journey_json)
        app.add_url_rule("/manager/edit-journey/<int:journey_id>", "edit_journey", edit_journey, methods=["GET", "POST"])
        app.add_url_rule("/manager/delete-journey/<int:journey_id>", "delete_journey", delete_journey, methods=["POST"])
        app.add_url_rule("/manager/delete-ponto/<int:employee_id>/<string:entry_date>", "delete_ponto", delete_ponto, methods=["POST"])
        app.add_url_rule("/manager/bulk-delete-ponto", "bulk_delete_ponto", bulk_delete_ponto, methods=["POST"])
        app.add_url_rule("/manager/bulk-archive-justification", "bulk_archive_justification", bulk_archive_justification, methods=["POST"])
        app.add_url_rule("/manager/review-badge/<int:employee_id>/<string:entry_date>/<string:stage>/<string:action>", "review_badge", review_badge, methods=["POST"])
        app.add_url_rule("/manager/save-manager-note", "save_manager_note", save_manager_note, methods=["POST"])
        app.add_url_rule("/manager/complete-retroactive-logs/<int:employee_id>", "complete_retroactive_logs_route", complete_retroactive_logs_route, methods=["POST"])


@login_required
@manager_required
@handle_errors
def register():
        form = RegisterForm()
        if form.validate_on_submit():
                return _handle_register(form)
        return render_template("register.html", form=form)


@login_required
@manager_required
def edit_employee(employee_id):
        form = ProfileForm()
        uow = new_uow()
        with uow:
                guard_response = _managed_employee_guard(uow, employee_id)
                if guard_response:
                        return guard_response
                return _render_edit_employee(uow, employee_id, form)


@login_required
@role_required(ROLE_ADMIN)
@handle_errors
def promote_user(user_id):
        uow = new_uow()
        services.promote_to_manager(uow, current_user.id, user_id)
        flash("Usuário promovido a Gestor!", "success")
        return redirect(url_for("management_panel"))


@login_required
def change_user_role(user_id):
        if current_user.role != ROLE_ADMIN:
                return {"success": False, "message": "Acesso não autorizado"}, 403
        new_role = request.json.get("role")
        if new_role not in [ROLE_EMPLOYEE, ROLE_GESTOR, ROLE_MANAGER, ROLE_ADMIN]:
                return {"success": False, "message": "Perfil inválido"}, 400
        uow = new_uow()
        with uow:
                return _change_role_response(uow, user_id, new_role)


@login_required
@role_required(ROLE_ADMIN)
@handle_errors
def demote_user(user_id):
        uow = new_uow()
        services.demote_to_employee(uow, current_user.id, user_id)
        flash("Usuário rebaixado para Funcionário!", "warning")
        return redirect(url_for("management_panel"))


@login_required
@manager_required
@handle_errors
def archive_justification(employee_id, entry_date):
        return _archive_justification(employee_id, entry_date)


@login_required
@manager_required
@handle_errors
def archived_justifications():
        uow = new_uow()
        with uow:
                return _render_archived(uow)


@login_required
@manager_required
@handle_errors
def archive_justification_action(employee_id, entry_date):
        return _archive_justification(employee_id, entry_date)


@login_required
@manager_required
@handle_errors
def review_justification(employee_id, entry_date):
        entry_date = parse_date_arg(entry_date)
        approved = request.form.get("action") == "approve"
        uow = new_uow()
        guard_response = _managed_employee_guard(uow, employee_id)
        if guard_response:
                return guard_response
        try:
                services.review_justification(uow, current_user.id, employee_id, entry_date, approved)
                flash("Justificativa aprovada." if approved else "Justificativa rejeitada.", "success")
        except ValueError as error:
                flash(str(error), "danger")
        return redirect(url_for("management_panel"))


@login_required
@manager_required
@handle_errors
def clock_requests_panel():
        uow = new_uow()
        with uow:
                if current_user.role in ADMIN_ROLES:
                        requests = services.list_all_clock_requests(uow)
                else:
                        requests = services.list_clock_requests_for_superior(uow, int(current_user.id))
                display = [_clock_request_row(uow, request) for request in requests]
                return render_template("clock_requests.html", requests=display)


@login_required
@manager_required
@handle_errors
def review_clock_request_route(request_id):
        approved = request.form.get("action") == "approve"
        reviewer_notes = request.form.get("reviewer_notes") or None
        uow = new_uow()
        try:
                services.review_clock_request(uow, int(current_user.id), request_id, approved, reviewer_notes)
                flash("Justificativa processada.", "success")
        except (ValueError, PermissionError) as error:
                flash(str(error), "danger")
        return redirect(url_for("clock_requests_panel"))


def _clock_request_row(uow, request):
        requester = uow.users.get_user_by_id(request.user_id)
        return {
                "id": request.request_id,
                "requester": (requester.profile.full_name or requester.email) if requester else "-",
                "entry_date": request.entry_date,
                "kind": request.kind,
                "stage": request.stage,
                "direction": request.direction,
                "proposed_time": request.proposed_time,
                "reason": request.reason,
                "status": request.status,
                "reviewer_notes": request.reviewer_notes,
                "created_at": request.created_at,
                "can_review": request.superior_id == int(current_user.id) and request.status == "pending",
        }


@login_required
@manager_required
@handle_errors
def extra_hours_panel():
        uow = new_uow()
        with uow:
                services.ensure_month_end_requests(uow)
                if current_user.role in ADMIN_ROLES:
                        requests = services.list_all_extra_hours(uow)
                else:
                        requests = services.list_extra_hours_for_superior(uow, int(current_user.id))
                display = [_extra_hours_row(uow, request) for request in requests]
                return render_template("extra_hours.html", requests=display)


@login_required
@manager_required
@handle_errors
def review_extra_hours_route(request_id):
        approved = request.form.get("action") == "approve"
        reviewer_notes = request.form.get("reviewer_notes") or None
        uow = new_uow()
        try:
                services.review_extra_hours_request(uow, int(current_user.id), request_id, approved, reviewer_notes)
                flash("Solicitação de horas extras processada.", "success")
        except (ValueError, PermissionError) as error:
                flash(str(error), "danger")
        return redirect(url_for("extra_hours_panel"))


@login_required
@manager_required
@handle_errors
def authorize_extra_hours_route(employee_id):
        uow = new_uow()
        try:
                period = parse_month_arg(request.form.get("month"))
                raw_hours = request.form.get("hours")
                minutes = int(round(float(raw_hours) * 60)) if raw_hours else None
                services.authorize_extra_hours(
                        uow, int(current_user.id), employee_id, period, minutes,
                        request.form.get("reason"),
                )
                flash("Saldo mensal de horas extras autorizado com sucesso.", "success")
        except (ValueError, PermissionError) as error:
                flash(str(error), "danger")
        return redirect_to_employee_logs(employee_id)


def _extra_hours_row(uow, request):
        requester = uow.users.get_user_by_id(request.user_id)
        return {
                "id": request.request_id,
                "requester": (requester.profile.full_name or requester.email) if requester else "-",
                "entry_date": request.entry_date,
                "period_label": request.entry_date.strftime("%m/%Y"),
                "requested_minutes": request.requested_minutes,
                "authorized_minutes": request.authorized_minutes,
                "reason": request.reason,
                "status": request.status,
                "reviewer_notes": request.reviewer_notes,
                "created_at": request.created_at,
                "can_review": request.superior_id == int(current_user.id) and request.status == "pending",
        }


@login_required
@manager_required
def management_panel():
        uow = new_uow()
        with uow:
                return _render_management_panel(uow)


@login_required
@manager_required
def update_user_analysis_date(employee_id):
        start_date = parse_date_arg(request.form.get("start_analysis_date"))
        uow = new_uow()
        with uow:
                guard_response = _managed_employee_guard(uow, employee_id)
                if guard_response:
                        return guard_response
                _apply_analysis_date(uow, employee_id, start_date)
        return redirect_to_employee_logs(employee_id)


@login_required
@manager_required
def review_correction(request_id, action):
        uow = new_uow()
        try:
                services.review_correction_request(uow, current_user.id, request_id, action == "approve")
                flash("Correção processada com sucesso.", "success")
        except ValueError as error:
                flash(str(error), "danger")
        except PermissionError as error:
                flash(str(error), "danger")
        return redirect(url_for("management_panel"))


@login_required
@manager_required
def view_employee_logs(employee_id):
        uow = new_uow()
        with uow:
                guard_response = _managed_employee_guard(uow, employee_id)
                if guard_response:
                        return guard_response
                return _render_employee_logs(uow, employee_id)


@login_required
@manager_required
def bulk_fix_ponto(employee_id):
        uow = new_uow()
        guard_response = _managed_employee_guard(uow, employee_id)
        if guard_response:
                return guard_response
        try:
                _apply_bulk_fixes(uow, employee_id)
                flash("Registros selecionados atualizados com sucesso.", "success")
        except Exception as error:
                flash(f"Erro ao processar correções: {str(error)}", "danger")
        return _bulk_redirect(employee_id)


@login_required
@manager_required
def add_vacation(employee_id):
        start_date = parse_date_arg(request.form.get("start_date"))
        end_date = parse_date_arg(request.form.get("end_date"))
        uow = new_uow()
        guard_response = _managed_employee_guard(uow, employee_id)
        if guard_response:
                return guard_response
        services.add_vacation(uow, current_user.id, employee_id, start_date, end_date)
        flash("Período de férias adicionado.", "success")
        return redirect(url_for("dashboard"))


@login_required
@manager_required
def add_attestation(employee_id):
        start_date = parse_date(request.form.get("start_date"))
        end_date = parse_date(request.form.get("end_date"))
        cid = (request.form.get("cid") or "").strip()
        start_time = parse_time(request.form.get("start_time"))
        end_time = parse_time(request.form.get("end_time"))
        if start_date is None or end_date is None or start_date is INVALID_DATE or end_date is INVALID_DATE:
                flash("Informe o período do atestado.", "danger")
                return redirect_to_employee_logs(employee_id)
        uow = new_uow()
        guard_response = _managed_employee_guard(uow, employee_id)
        if guard_response:
                return guard_response
        try:
                services.add_attestation(uow, current_user.id, employee_id, start_date, end_date, cid or None, start_time, end_time)
        except ValueError as error:
                flash(str(error), "danger")
                return redirect_to_employee_logs(employee_id)
        flash("Atestado lançado com sucesso.", "success")
        return redirect_to_employee_logs(employee_id)


@login_required
@manager_required
def remove_attestation_day(employee_id, entry_date):
        entry_date = parse_date_arg(entry_date)
        uow = new_uow()
        guard_response = _managed_employee_guard(uow, employee_id)
        if guard_response:
                return guard_response
        try:
                services.remove_attestation_day(uow, current_user.id, employee_id, entry_date)
        except ValueError as error:
                flash(str(error), "danger")
                return redirect_to_employee_logs(employee_id)
        flash("Atestado removido para o dia.", "success")
        return redirect_to_employee_logs(employee_id)


@login_required
@manager_required
def remove_vacation_day(employee_id, entry_date):
        entry_date = parse_date_arg(entry_date)
        uow = new_uow()
        guard_response = _managed_employee_guard(uow, employee_id)
        if guard_response:
                return guard_response
        try:
                services.remove_vacation_day(uow, current_user.id, employee_id, entry_date)
        except ValueError as error:
                flash(str(error), "danger")
                return redirect_to_employee_logs(employee_id)
        flash("Férias removida para o dia.", "success")
        return redirect_to_employee_logs(employee_id)


@login_required
@manager_required
def remove_missing_excuse(employee_id, entry_date):
        entry_date = parse_date_arg(entry_date)
        uow = new_uow()
        guard_response = _managed_employee_guard(uow, employee_id)
        if guard_response:
                return guard_response
        try:
                services.remove_missing_excuse(uow, current_user.id, employee_id, entry_date)
        except ValueError as error:
                flash(str(error), "danger")
                return redirect_to_employee_logs(employee_id)
        flash("Abono de falta removido.", "success")
        return redirect_to_employee_logs(employee_id)


@login_required
@manager_required
def add_holiday():
        holiday_date = parse_date_arg(request.form.get("holiday_date"))
        description = request.form.get("description")
        mandatory = request.form.get("is_mandatory") == "on"
        uow = new_uow()
        services.add_holiday(uow, current_user.id, holiday_date, description, mandatory)
        flash("Feriado adicionado.", "success")
        return redirect(url_for("dashboard"))


@login_required
@manager_required
def add_facultativo():
        start_date = parse_date(request.form.get("start_date"))
        end_date = parse_date(request.form.get("end_date"))
        description = (request.form.get("description") or "").strip()
        start_time = parse_time(request.form.get("start_time"))
        end_time = parse_time(request.form.get("end_time"))
        if start_date is None or end_date is None or start_date is INVALID_DATE or end_date is INVALID_DATE:
                flash("Informe o período do ponto facultativo.", "danger")
                return redirect(url_for("management_panel"))
        uow = new_uow()
        try:
                services.add_facultativo(uow, current_user.id, start_date, end_date, description, start_time, end_time)
        except ValueError as error:
                flash(str(error), "danger")
                return redirect(url_for("management_panel"))
        flash("Ponto facultativo lançado.", "success")
        return redirect(url_for("management_panel"))


@login_required
@manager_required
def delete_user(user_id):
        uow = new_uow()
        guard_response = _managed_employee_guard(uow, user_id)
        if guard_response:
                return guard_response
        services.delete_user(uow, current_user.id, user_id)
        flash("Usuário desativado. O histórico foi preservado.", "warning")
        return redirect(url_for("management_panel"))


@login_required
@manager_required
def reset_user_password(user_id):
        uow = new_uow()
        with uow:
                guard_response = _managed_employee_guard(uow, user_id)
                if guard_response:
                        return guard_response
                return _send_password_reset(uow, user_id)


@login_required
@manager_required
def set_schedule(employee_id):
        uow = new_uow()
        guard_response = _managed_employee_guard(uow, employee_id)
        if guard_response:
                return guard_response
        form = WorkScheduleForm()
        _load_journey_choices(uow, form)
        if form.validate_on_submit():
                response = _apply_schedule_form(uow, employee_id, form)
                if response:
                        return response
        with uow:
                employee = uow.users.get_user_by_id(employee_id)
                _prefill_schedule_form(form, employee)
                journeys = services.list_journey_types(uow)
                return render_template("set_schedule.html", form=form, employee=employee, journeys=journeys)


@login_required
@manager_required
def manage_journeys():
        uow = new_uow()
        form = JourneyTypeForm()
        if form.validate_on_submit():
                _create_journey_from_form(uow, form)
                flash("Tipo de Jornada criado.", "success")
                return redirect(url_for("management_panel"))
        with uow:
                journeys = services.list_journey_types(uow)
                return render_template("manage_journeys.html", form=form, journeys=journeys)


@login_required
def get_journey_json(journey_id):
        if not is_management_role(current_user.role):
                return {"error": "Unauthorized"}, 403
        uow = new_uow()
        with uow:
                journey = uow.session.execute(select(JourneyType).where(JourneyType.journey_id == journey_id)).scalar_one_or_none()
                if not journey:
                        return {"error": "Not found"}, 404
                return _journey_payload(journey)


@login_required
@manager_required
def edit_journey(journey_id):
        uow = new_uow()
        form = JourneyTypeForm()
        if form.validate_on_submit():
                response = _update_journey_from_form(uow, journey_id, form)
                if response:
                        return response
        with uow:
                journey = services.get_journey_type(uow, journey_id)
                if not journey:
                        flash("Jornada não encontrada.", "danger")
                        return redirect(url_for("manage_journeys"))
                if request.method != "POST":
                        _prefill_journey_form(form, journey)
                return render_template("edit_journey.html", form=form, journey=journey)


@login_required
@manager_required
def delete_journey(journey_id):
        uow = new_uow()
        services.delete_journey_type(uow, current_user.id, journey_id)
        flash("Tipo de Jornada excluído.", "warning")
        return redirect(url_for("manage_journeys"))


@login_required
@manager_required
def delete_ponto(employee_id, entry_date):
        entry_date = parse_date_arg(entry_date)
        uow = new_uow()
        guard_response = _managed_employee_guard(uow, employee_id)
        if guard_response:
                return guard_response
        services.delete_ponto_entry(uow, current_user.id, employee_id, entry_date)
        flash("Registro de ponto excluído.", "warning")
        return _ponto_redirect(employee_id)


@login_required
@manager_required
@handle_errors
def bulk_delete_ponto():
        items = _parse_bulk_items(request.form.getlist("items"))
        if not items:
                flash("Nenhum registro selecionado.", "warning")
                return redirect(url_for("management_panel"))
        uow = new_uow()
        try:
                deleted = services.bulk_delete_ponto_entries(uow, int(current_user.id), items)
        except PermissionError as error:
                flash(str(error), "danger")
                return redirect(url_for("management_panel"))
        flash(f"{deleted} registro(s) excluído(s) em lote.", "warning")
        return redirect(url_for("management_panel"))


@login_required
@manager_required
@handle_errors
def bulk_archive_justification():
        items = _parse_bulk_items(request.form.getlist("items"))
        if not items:
                flash("Nenhum registro selecionado.", "warning")
                return redirect(url_for("management_panel"))
        uow = new_uow()
        try:
                archived = services.bulk_dismiss_justifications(uow, int(current_user.id), items)
        except PermissionError as error:
                flash(str(error), "danger")
                return redirect(url_for("management_panel"))
        flash(f"{archived} justificativa(s) arquivada(s) em lote.", "info")
        return redirect(url_for("management_panel"))


def _parse_bulk_items(raw_items):
        """Convert ``employee_id:entry_date`` strings into ``(employee_id, date)`` tuples."""
        items = []
        for raw in raw_items:
                if not raw or ":" not in raw:
                        continue
                employee_id_str, entry_date_str = raw.split(":", 1)
                try:
                        employee_id = int(employee_id_str)
                        entry_date = parse_date_arg(entry_date_str)
                except ValueError:
                        continue
                items.append((employee_id, entry_date))
        return items


@login_required
def review_badge(employee_id, entry_date, stage, action):
        if current_user.role not in ADMIN_ROLES:
                flash("Apenas o Administrador pode realizar esta ação.", "danger")
                return redirect_to_employee_logs(employee_id)
        entry_date = parse_date_arg(entry_date)
        uow = new_uow()
        try:
                services.review_anomaly_badge(uow, int(current_user.id), employee_id, entry_date, stage, action)
                flash("Badge de anomalia atualizado com sucesso.", "success")
        except Exception as error:
                flash(str(error), "danger")
        return redirect_to_employee_logs(employee_id)


@login_required
@manager_required
@handle_errors
def save_manager_note():
        employee_id = int(request.form.get("employee_id"))
        entry_date = parse_date_arg(request.form.get("entry_date"))
        note_text = request.form.get("note_text")
        uow = new_uow()
        guard_response = _managed_employee_guard(uow, employee_id)
        if guard_response:
                return guard_response
        with uow:
                user = uow.users.get_user_by_id(employee_id)
                ponto = next((entry for entry in user.time_entries if entry.entry_date == entry_date), None)
                if not ponto:
                        return {"status": "error", "message": "Registro não encontrado."}, 404
                services.manual_ponto_correction(
                        uow, current_user.id, employee_id, entry_date,
                        ponto.arrival, ponto.lunch_start, ponto.lunch_end, ponto.departure,
                        manager_notes=note_text,
                )
        return {"status": "success"}


@login_required
def complete_retroactive_logs_route(employee_id):
        if current_user.role not in ADMIN_ROLES:
                flash("Apenas administradores e gestores podem realizar esta ação.", "danger")
                return redirect_to_employee_logs(employee_id)
        end_date = parse_date(request.form.get("end_date"))
        fill_with_schedule = request.form.get("fill_with_schedule") == "on"
        fill_blank_existing = request.form.get("fill_blank_existing") == "on"
        overwrite_existing = request.form.get("overwrite_existing") == "on"
        if end_date is None or end_date is INVALID_DATE:
                flash("Informe uma data final válida.", "danger")
                return redirect_to_employee_logs(employee_id)
        manual_arrival = parse_time(request.form.get("manual_arrival"))
        manual_lunch_start = parse_time(request.form.get("manual_lunch_start"))
        manual_lunch_end = parse_time(request.form.get("manual_lunch_end"))
        manual_departure = parse_time(request.form.get("manual_departure"))
        uow = new_uow()
        try:
                created, updated, skipped = services.complete_retroactive_logs(
                        uow, current_user.id, employee_id, end_date, fill_with_schedule,
                        fill_blank_existing=fill_blank_existing,
                        overwrite_existing=overwrite_existing,
                        manual_arrival=manual_arrival,
                        manual_lunch_start=manual_lunch_start,
                        manual_lunch_end=manual_lunch_end,
                        manual_departure=manual_departure,
                )
                parts = []
                if created:
                        parts.append(f"{created} criados")
                if updated:
                        parts.append(f"{updated} atualizados")
                if skipped:
                        parts.append(f"{skipped} ignorados")
                flash(f"Processo concluído: {', '.join(parts)}.", "success")
        except ValueError as error:
                flash(str(error), "danger")
        except Exception as error:
                flash(f"Erro ao completar logs: {str(error)}", "danger")
        return redirect_to_employee_logs(employee_id)




def _handle_register(form):
        try:
                is_new = _register_or_none(form)
                return _send_invitation(form, is_new)
        except Exception as error:
                flash(f"Erro ao cadastrar usuário: {str(error)}", "danger")
                return render_template("register.html", form=form)


def _register_or_none(form):
        uow = new_uow()
        try:
                services.register_user(uow, form.email.data, role=form.role.data, registered_by_id=current_user.id)
                return True
        except ValueError as error:
                if "already exists" in str(error).lower():
                        return False
                raise


def _send_invitation(form, is_new):
        with new_uow() as uow:
                user = uow.users.get_user_by_email(form.email.data)
                if user is None:
                        flash("Usuário não encontrado.", "danger")
                        return redirect(url_for("dashboard"))
                raw = token_service.issue_token(uow, user.user_id, TOKEN_KIND_INVITE, INVITE_TOKEN_MAX_AGE)
                setup_url = url_for("accept_invite", token=raw, _external=True)
                html = render_template("emails/welcome_invite.html", setup_url=setup_url)
                fallback = flask_app.send_email_with_fallback(
                        form.email.data, "Bem-vindo ao Banco de Horas - Ative sua conta", html
                )
        if fallback is not None:
                return fallback
        if is_new:
                flash("Usuário cadastrado! Um convite foi enviado por e-mail.", "success")
        else:
                flash("O usuário já estava cadastrado. O convite foi reenviado com sucesso.", "info")
        return redirect(url_for("dashboard"))


def _render_edit_employee(uow, employee_id, form):
        employee = uow.users.get_user_by_id(employee_id)
        if not employee:
                flash("Funcionário não encontrado.", "danger")
                return redirect(url_for("management_panel"))
        if form.validate_on_submit():
                _save_employee_profile(uow, employee_id, form)
                flash(f"Perfil de {employee.profile.full_name or employee.email} atualizado!", "success")
                return redirect(url_for("management_panel"))
        if request.method != "POST":
                _populate_employee_form(form, employee)
        return render_template("complete_profile.html", form=form, title=f"Editar Perfil: {employee.email}")


def _save_employee_profile(uow, employee_id, form):
        services.update_user_profile(
                uow, employee_id,
                form.registration_number.data,
                form.cpf.data,
                form.department.data,
                form.position.data,
                form.secretariat.data,
                form.full_name.data,
                birth_date=form.birth_date.data,
        )


def _populate_employee_form(form, employee):
        form.registration_number.data = employee.profile.registration_number
        form.cpf.data = employee.profile.cpf
        form.department.data = employee.profile.department
        form.position.data = employee.profile.position
        form.secretariat.data = employee.profile.secretariat
        form.full_name.data = employee.profile.full_name
        form.birth_date.data = employee.profile.birth_date


def _change_role_response(uow, user_id, new_role):
        employee = uow.users.get_user_by_id(user_id)
        if not employee:
                return {"success": False, "message": "Usuário não encontrado"}, 404
        old_role = employee.role.value if hasattr(employee.role, "value") else employee.role
        employee.role = UserRole(new_role)
        action = "PROMOTE_USER" if new_role in [ROLE_GESTOR, ROLE_MANAGER, ROLE_ADMIN] else "DEMOTE_USER"
        log_action(uow, current_user.id, action, target_id=user_id, details=f"Perfil alterado de {old_role} para {new_role}")
        return {"success": True, "message": "Perfil atualizado com sucesso!"}


def _archive_justification(employee_id, entry_date):
        entry_date = parse_date_arg(entry_date)
        uow = new_uow()
        guard_response = _managed_employee_guard(uow, employee_id)
        if guard_response:
                return guard_response
        services.dismiss_justification(uow, current_user.id, employee_id, entry_date)
        flash("Justificativa arquivada com sucesso.", "info")
        return redirect(url_for("management_panel"))


def _render_archived(uow):
        employees = services.get_all_employees(uow, requester_id=int(current_user.id))
        archived = _dismissed_entries(employees)
        employee_id = request.args.get("employee_id")
        if employee_id:
                archived = [entry for entry in archived if entry["emp"].user_id == int(employee_id)]
        date_str = request.args.get("date")
        if date_str:
                target_date = parse_date_arg(date_str)
                archived = [entry for entry in archived if entry["ponto"].entry_date == target_date]
        return render_template(
                "archived_justifications.html",
                archived_justs=archived,
                employees=employees,
                selected_emp=int(employee_id) if employee_id else None,
                selected_date=date_str,
        )


def _render_management_panel(uow):
        services.ensure_month_end_requests(uow)
        employees = services.get_all_employees(uow, requester_id=int(current_user.id))
        _refresh_all(uow, employees)
        return render_template(
                "manager_dashboard.html",
                employees=employees,
                today=date.today(),
                analysis_date=services.get_start_analysis_date(uow),
                faltas=_faltas(employees),
                justificativas=_justificativas(employees),
                pending_corrections=_corrections_display(uow),
                pending_extra_hours=_extra_hours_pending_display(uow),
                holidays=_holidays_serialized(uow),
        )


def _refresh_all(uow, employees):
        for employee in employees:
                uow.session.refresh(employee)


def _faltas(employees):
        result = [{"emp": employee, "ponto": entry} for employee in employees for entry in employee.time_entries if _shows_on_falta(entry)]
        return _apply_absence_filters(result)


def _justificativas(employees):
        result = [{"emp": employee, "ponto": entry} for employee in employees for entry in employee.time_entries if _shows_on_justificativa(entry)]
        return _apply_absence_filters(result)


def _apply_absence_filters(result):
        emp_filter = request.args.get("emp_filter")
        if emp_filter:
                result = [item for item in result if item["emp"].user_id == int(emp_filter)]
        date_filter = request.args.get("date_filter")
        if date_filter:
                target = parse_date_arg(date_filter)
                result = [item for item in result if item["ponto"].entry_date == target]
        return result


def _shows_on_falta(entry):
        """An absence/anomaly that has not been justified, corrected or dismissed."""
        if entry.status in (PontoStatus.DISMISSED, PontoStatus.CORRECTED):
                return False
        if entry.justification:
                return False
        return entry.status == PontoStatus.MISSING or bool(entry.notes)


def _shows_on_justificativa(entry):
        """A submitted justification awaiting/after review (not archived)."""
        if entry.status in (PontoStatus.DISMISSED, PontoStatus.CORRECTED):
                return False
        return bool(entry.justification)


def _dismissed_entries(employees):
        return [{"emp": employee, "ponto": entry} for employee in employees for entry in employee.time_entries if entry.status == PontoStatus.DISMISSED]


def _corrections_display(uow):
        pending = services.list_pending_corrections(uow, int(current_user.id))
        return [_correction_row(uow, request) for request in pending]


def _extra_hours_pending_display(uow):
        pending = services.list_pending_extra_hours(uow, int(current_user.id))
        return [_extra_hours_row(uow, request) for request in pending]


def _correction_row(uow, request):
        user = uow.users.get_user_by_id(request.user_id)
        return {
                "id": request.request_id,
                "user_name": user.profile.full_name or user.email,
                "date": request.ponto_date,
                "stage": request.stage,
                "time": request.proposed_time,
        }


def _holidays_serialized(uow):
        from src.domain.model import Holiday
        holidays = uow.session.execute(select(Holiday).order_by(Holiday.holiday_date)).scalars().all()
        return [{"date": holiday.holiday_date.strftime(DATE_FORMAT), "description": holiday.description} for holiday in holidays]


def _apply_analysis_date(uow, employee_id, start_date):
        employee = uow.users.get_user_by_id(employee_id)
        if employee:
                employee.profile = UserProfile(
                        registration_number=employee.profile.registration_number,
                        cpf=employee.profile.cpf,
                        department=employee.profile.department,
                        position=employee.profile.position,
                        secretariat=employee.profile.secretariat,
                        full_name=employee.profile.full_name,
                        start_analysis_date=start_date,
                )
                uow.commit()
                flash(f"Data de início de análise de {employee.profile.full_name or employee.email} atualizada.", "success")
        else:
                flash("Funcionário não encontrado.", "danger")


def _render_employee_logs(uow, employee_id):
        services.ensure_month_end_requests(uow, employee_id)
        employee = uow.users.get_user_by_id(employee_id)
        if not employee:
                flash("Funcionário não encontrado.", "danger")
                return redirect(url_for("dashboard"))
        uow.session.refresh(employee)
        start_date = parse_date(request.args.get("start_date"))
        end_date = parse_date(request.args.get("end_date"))
        recent_entries = _filter_log_entries(employee.time_entries, start_date, end_date)
        attestations = sorted(employee.attestations, key=lambda att: att.start_date, reverse=True)
        month_summaries = {
                f"{row['year']:04d}-{row['month']:02d}": row
                for row in monthly_balance_summary(employee)
        }
        return render_template(
                "view_employee_logs.html",
                employee=employee,
                recent_entries=recent_entries,
                attestations=attestations,
                month_summaries=month_summaries,
        )


def _filter_log_entries(entries, start_date, end_date):
        sorted_entries = sorted(entries, key=lambda entry: entry.entry_date, reverse=True)
        if start_date and end_date:
                return [entry for entry in sorted_entries if start_date <= entry.entry_date <= end_date]
        if start_date:
                return [entry for entry in sorted_entries if entry.entry_date == start_date]
        if end_date:
                return [entry for entry in sorted_entries if entry.entry_date == end_date]
        return sorted_entries


def _apply_bulk_fixes(uow, employee_id):
        dates = request.form.getlist("dates")
        emp_ids = request.form.getlist("emp_ids")
        selected_points = request.form.getlist("selected_points")
        if emp_ids and len(emp_ids) == len(dates):
                for index, entry_date_str in enumerate(dates):
                        _fix_emp_entry(uow, emp_ids[index], entry_date_str, selected_points, prefix_fields=True)
        else:
                for entry_date_str in dates:
                        _fix_emp_entry(uow, employee_id, entry_date_str, selected_points, prefix_fields=False)


def _fix_emp_entry(uow, employee_id, entry_date_str, selected_points, prefix_fields):
        key = f"{employee_id}_{entry_date_str}" if prefix_fields else entry_date_str
        if key not in selected_points:
                return
        entry_date = parse_date_arg(entry_date_str)
        form_key = f"{employee_id}_{entry_date_str}" if prefix_fields else entry_date_str
        services.manual_ponto_correction(
                uow,
                current_user.id,
                int(employee_id),
                entry_date,
                parse_time(request.form.get(f"arrival_{form_key}")),
                parse_time(request.form.get(f"lunch_start_{form_key}")),
                parse_time(request.form.get(f"lunch_end_{form_key}")),
                parse_time(request.form.get(f"departure_{form_key}")),
                manager_notes=request.form.get(f"manager_notes_{entry_date_str}"),
        )


def _bulk_redirect(employee_id):
        if employee_id != 0:
                return redirect_to_employee_logs(employee_id)
        return redirect(url_for("management_panel"))


def _ponto_redirect(employee_id):
        referrer = request.referrer or ""
        if "management" in referrer:
                return redirect(url_for("management_panel"))
        return redirect_to_employee_logs(employee_id)


def _send_password_reset(uow, user_id):
        user = uow.users.get_user_by_id(user_id)
        if not user:
                flash("Usuário não encontrado.", "danger")
                return redirect(url_for("management_panel"))
        raw = token_service.issue_token(uow, user.user_id, TOKEN_KIND_RESET, PASSWORD_RESET_TOKEN_MAX_AGE)
        reset_url = url_for("reset_password", token=raw, _external=True)
        html = render_template("emails/reset_password.html", reset_url=reset_url)
        fallback = flask_app.send_email_with_fallback(
                user.email, "Redefinição de Senha Solicitada", html
        )
        if fallback is not None:
                return fallback
        flash("Link de redefinição enviado para o e-mail do usuário.", "success")
        return redirect_to_employee_logs(user_id)


def _load_journey_choices(uow, form):
        with uow:
                journeys = services.list_journey_types(uow)
                choices = [(journey.journey_id, journey.name) for journey in journeys]
        form.journey_type.choices = [(0, "Selecione um template...")] + choices


def _apply_schedule_form(uow, employee_id, form):
        try:
                journey_id = int(request.form.get("journey_type", 0))
                rotation_start = _parse_rotation_start(form.rotation_start_date.data)
                values = _resolve_schedule(uow, form, journey_id)
                services.set_work_schedule(
                        uow, current_user.id, employee_id,
                        values.arrival, values.lunch_start, values.lunch_end, values.departure,
                        values.tolerance,
                        has_lunch_break=values.has_lunch_break,
                        schedule_type=values.schedule_type,
                        rotation_start_date=rotation_start,
                )
                if journey_id == 0 and form.save_as_new.data:
                        _save_journey_template(uow, form, values)
                flash("Horário de trabalho configurado.", "success")
                return redirect_to_employee_logs(employee_id)
        except Exception as error:
                flash(f"Erro: {str(error)}", "danger")
                return None


def _save_journey_template(uow, form, values):
        services.create_journey_type(
                uow, current_user.id, form.save_as_new.data,
                values.arrival, values.lunch_start, values.lunch_end, values.departure,
                values.tolerance,
                has_lunch_break=values.has_lunch_break,
                schedule_type=values.schedule_type,
        )
        flash(f"Template '{form.save_as_new.data}' salvo!", "info")


def _resolve_schedule(uow, form, journey_id):
        if journey_id > 0:
                journey = services.get_journey_type(uow, journey_id)
                if not journey:
                        raise ValueError("Modelo de jornada não encontrado.")
                return _ScheduleValues(
                        journey.expected_arrival,
                        journey.expected_lunch_start,
                        journey.expected_lunch_end,
                        journey.expected_departure,
                        journey.tolerance_minutes,
                        journey.has_lunch_break,
                        journey.schedule_type.value,
                )
        return _ScheduleValues(
                parse_time(form.arrival.data),
                parse_time(form.lunch_start.data),
                parse_time(form.lunch_end.data),
                parse_time(form.departure.data),
                int(form.tolerance.data),
                form.has_lunch_break.data,
                form.schedule_type.data,
        )


def _parse_rotation_start(value):
        if not value:
                return None
        try:
                return parse_date_arg(value)
        except ValueError:
                return None


def _prefill_schedule_form(form, employee):
        if request.method == "POST" or not employee.work_schedule:
                return
        schedule = employee.work_schedule
        form.arrival.data = schedule.expected_arrival.strftime(TIME_FORMAT)
        form.has_lunch_break.data = schedule.has_lunch_break
        form.lunch_start.data = schedule.expected_lunch_start.strftime(TIME_FORMAT) if schedule.expected_lunch_start else ""
        form.lunch_end.data = schedule.expected_lunch_end.strftime(TIME_FORMAT) if schedule.expected_lunch_end else ""
        form.departure.data = schedule.expected_departure.strftime(TIME_FORMAT)
        form.tolerance.data = str(schedule.tolerance_minutes)


def _create_journey_from_form(uow, form):
        services.create_journey_type(
                uow, current_user.id, form.name.data,
                parse_time(form.arrival.data),
                parse_time(form.lunch_start.data),
                parse_time(form.lunch_end.data),
                parse_time(form.departure.data),
                int(form.tolerance.data),
                has_lunch_break=form.has_lunch_break.data,
                schedule_type=form.schedule_type.data,
        )


def _journey_payload(journey):
        return {
                "arrival": journey.expected_arrival.strftime(TIME_FORMAT),
                "has_lunch_break": journey.has_lunch_break,
                "lunch_start": journey.expected_lunch_start.strftime(TIME_FORMAT) if journey.expected_lunch_start else "",
                "lunch_end": journey.expected_lunch_end.strftime(TIME_FORMAT) if journey.expected_lunch_end else "",
                "departure": journey.expected_departure.strftime(TIME_FORMAT),
                "tolerance": journey.tolerance_minutes,
                "schedule_type": journey.schedule_type.value,
        }


def _update_journey_from_form(uow, journey_id, form):
        try:
                services.update_journey_type(
                        uow, current_user.id, journey_id, form.name.data,
                        parse_time(form.arrival.data),
                        parse_time(form.lunch_start.data),
                        parse_time(form.lunch_end.data),
                        parse_time(form.departure.data),
                        int(form.tolerance.data),
                        has_lunch_break=form.has_lunch_break.data,
                        schedule_type=form.schedule_type.data,
                )
                flash("Tipo de Jornada atualizado.", "success")
                return redirect(url_for("manage_journeys"))
        except Exception as error:
                flash(f"Erro: {str(error)}", "danger")
                return None


def _prefill_journey_form(form, journey):
        form.name.data = journey.name
        form.has_lunch_break.data = journey.has_lunch_break
        form.arrival.data = journey.expected_arrival.strftime(TIME_FORMAT)
        form.lunch_start.data = journey.expected_lunch_start.strftime(TIME_FORMAT) if journey.expected_lunch_start else ""
        form.lunch_end.data = journey.expected_lunch_end.strftime(TIME_FORMAT) if journey.expected_lunch_end else ""
        form.departure.data = journey.expected_departure.strftime(TIME_FORMAT)
        form.tolerance.data = str(journey.tolerance_minutes)
        form.schedule_type.data = journey.schedule_type.value
