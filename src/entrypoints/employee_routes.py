import calendar as _calendar
from collections import defaultdict
from datetime import date, datetime

from flask import flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required

from src.entrypoints.forms import ProfileForm
from src.entrypoints.web_helpers import INVALID_DATE, flash_redirect, get_maps_url, is_management_role, new_uow, parse_date, parse_date_arg, parse_time_arg
from src.service_layer import services
from src.config import ADMIN_ROLES, CLOCK_REQUEST_KIND_ATRASO, CORRECTION_STATUS_APPROVED, MINUTES_PER_HOUR, RECENT_ENTRIES_DEFAULT_COUNT, ROLE_EMPLOYEE, TIME_FORMAT


def register_routes(app):
        app.add_url_rule("/dashboard", "dashboard", dashboard)
        app.add_url_rule("/choose-journey", "choose_journey", choose_journey, methods=["GET", "POST"])
        app.add_url_rule("/complete-profile", "complete_profile", complete_profile, methods=["GET", "POST"])
        app.add_url_rule("/profile", "profile", profile, methods=["GET", "POST"])
        app.add_url_rule("/submit-correction", "submit_correction", submit_correction, methods=["POST"])
        app.add_url_rule("/submit-justification", "submit_justification", submit_justification, methods=["POST"])
        app.add_url_rule("/clock-request", "clock_request", clock_request, methods=["POST"])
        app.add_url_rule("/extra-hours", "extra_hours_request", extra_hours_request, methods=["POST"])
        app.add_url_rule("/notifications/read", "mark_notifications_read", mark_notifications_read, methods=["POST"])
        app.add_url_rule("/clock", "clock", clock, methods=["POST"])
        app.add_url_rule("/update-note", "update_note", update_note, methods=["POST"])
        app.add_url_rule("/download-report/<int:user_id>", "download_report", download_report)


@login_required
def dashboard():
        if not current_user.is_profile_complete:
                return redirect(url_for("complete_profile"))
        if current_user.role == ROLE_EMPLOYEE and not current_user.has_schedule:
                return redirect(url_for("choose_journey"))
        start_date_str = request.args.get("start_date")
        end_date_str = request.args.get("end_date")
        uow = new_uow()
        with uow:
                user = uow.users.get_user_by_id(current_user.id)
                if not user:
                        flash("Usuário não encontrado", "danger")
                        return redirect(url_for("logout"))
                uow.session.refresh(user)
                clock_requests = services.list_clock_requests_for_user(uow, current_user.id)
                extra_hours_requests = services.list_extra_hours_for_user(uow, current_user.id)
                return _render_dashboard(user, start_date_str, end_date_str, clock_requests, extra_hours_requests)


@login_required
def choose_journey():
        if current_user.role != ROLE_EMPLOYEE:
                return redirect(url_for("dashboard"))
        uow = new_uow()
        with uow:
                return _choose_journey(uow)


@login_required
def complete_profile():
        if current_user.is_profile_complete:
                return redirect(url_for("dashboard"))
        form = ProfileForm()
        if form.validate_on_submit():
                _save_profile(current_user.id, form)
                flash("Perfil preenchido com sucesso!", "success")
                return redirect(url_for("dashboard"))
        return render_template("complete_profile.html", form=form)


@login_required
def profile():
        uow = new_uow()
        with uow:
                return _render_profile(uow)


@login_required
def submit_correction():
        try:
                ponto_date = parse_date_arg(request.form.get("ponto_date"))
                proposed_time = parse_time_arg(request.form.get("proposed_time"))
                uow = new_uow()
                services.submit_correction_request(uow, current_user.id, ponto_date, request.form.get("stage"), proposed_time)
                flash("Pedido de correção enviado para análise.", "success")
        except Exception as error:
                return flash_redirect("dashboard", f"Erro ao enviar correção: {str(error)}")


@login_required
def submit_justification():
        try:
                entry_date = parse_date_arg(request.form.get("entry_date"))
                uow = new_uow()
                services.submit_justification(uow, current_user.id, entry_date, request.form.get("justification"))
                flash("Justificativa enviada para análise.", "success")
        except Exception as error:
                return flash_redirect("dashboard", f"Erro ao enviar justificativa: {str(error)}")
        return redirect(url_for("dashboard"))


@login_required
def clock_request():
        try:
                entry_date = parse_date_arg(request.form.get("entry_date"))
                kind = request.form.get("kind") or CLOCK_REQUEST_KIND_ATRASO
                stage = request.form.get("stage")
                direction = request.form.get("direction")
                proposed_time = parse_time_arg(request.form.get("proposed_time")) if kind == CLOCK_REQUEST_KIND_ATRASO else None
                reason = request.form.get("reason") or None
                uow = new_uow()
                services.create_clock_request(
                        uow, current_user.id, entry_date,
                        stage=stage, direction=direction, proposed_time=proposed_time,
                        reason=reason, kind=kind,
                )
                flash("Justificativa enviada ao seu superior para aprovação.", "success")
        except Exception as error:
                return flash_redirect("dashboard", f"Erro ao enviar justificativa: {str(error)}")
        return redirect(url_for("dashboard"))


@login_required
def extra_hours_request():
        try:
                entry_date = parse_date_arg(request.form.get("entry_date"))
                raw_hours = request.form.get("hours")
                minutes = int(round(float(raw_hours) * 60)) if raw_hours else 0
                uow = new_uow()
                services.create_extra_hours_request(
                        uow, current_user.id, entry_date, minutes, request.form.get("reason"),
                )
                flash("Solicitação de horas extras enviada ao seu superior.", "success")
        except Exception as error:
                return flash_redirect("dashboard", f"Erro ao solicitar horas extras: {str(error)}")
        return redirect(url_for("dashboard"))


@login_required
def mark_notifications_read():
        uow = new_uow()
        services.mark_notifications_as_read(uow, current_user.id)
        return {"status": "ok"}


@login_required
def clock():
        uow = new_uow()
        try:
                message = services.clock_in_out(uow, current_user.id, request.form.get("location"), stage=request.form.get("stage"), notes=request.form.get("notes"))
                flash(message, "info")
        except ValueError as error:
                flash(str(error), "warning")
        return redirect(url_for("dashboard"))


@login_required
def update_note():
        try:
                entry_date = parse_date_arg(request.form.get("entry_date"))
                _save_note(current_user.id, entry_date, request.form.get("notes"))
        except Exception as error:
                return flash_redirect("dashboard", f"Erro ao salvar nota: {str(error)}")
        return redirect(url_for("dashboard"))


@login_required
def download_report(user_id):
        if current_user.id != user_id and not is_management_role(current_user.role):
                return flash_redirect("dashboard", "Acesso não autorizado.")
        if current_user.id != user_id:
                uow = new_uow()
                with uow:
                        try:
                                services.ensure_managed_user(uow, int(current_user.id), user_id)
                        except PermissionError as error:
                                return flash_redirect("dashboard", str(error))
        start_date = _report_date("start_date")
        if start_date is INVALID_DATE:
                return flash_redirect("dashboard", "Formato de data inválido.")
        end_date = _report_date("end_date")
        if end_date is INVALID_DATE:
                return flash_redirect("dashboard", "Formato de data inválido.")
        return _send_report(user_id, start_date, end_date)


def _render_dashboard(user, start_date_str, end_date_str, clock_requests, extra_hours_requests=None):
        start_date = parse_date(start_date_str)
        end_date = parse_date(end_date_str)
        today_date = date.today()
        ponto_hoje = _entry_for(user, today_date)
        expected_daily = _expected_daily(user.work_schedule)
        calendar_year, calendar_month = _calendar_month(request.args.get("month"))
        calendar_grid, prev_month, next_month, month_label = _build_calendar(clock_requests, calendar_year, calendar_month)
        authorized_extra_today = _authorized_extra_today(
                ponto_hoje, extra_hours_requests or [], today_date,
        )
        saldo_dia = _saldo_dia(ponto_hoje, expected_daily, authorized_extra_today)
        return render_template(
                "employee_dashboard.html",
                recent_entries=_recent_entries(user, start_date, end_date),
                current_stage=ponto_hoje.current_stage if ponto_hoje else "Chegada",
                sched_data=_sched_data(user.work_schedule),
                maps_url=_maps_url(ponto_hoje),
                filter_start_date=start_date_str,
                filter_end_date=end_date_str,
                saldo_dia=saldo_dia,
                authorized_extra_today=authorized_extra_today,
                unauthorized_extra=_unauthorized_extra(ponto_hoje, expected_daily, authorized_extra_today),
                extra_hours_requests=extra_hours_requests or [],
                expected_daily=expected_daily,
                saldo_total=user.total_balance if user.work_schedule else 0,
                worked_hoje=ponto_hoje.worked_minutes if ponto_hoje else 0,
                ponto_hoje=ponto_hoje,
                last_clock_time=_last_clock_time(ponto_hoje),
                calendar_grid=calendar_grid,
                calendar_year=calendar_year,
                calendar_month=calendar_month,
                prev_month=prev_month,
                next_month=next_month,
                month_label=month_label,
        )


_MONTH_NAMES = [
        "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
        "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro",
]


def _calendar_month(raw):
        """Parse ``?month=YYYY-MM``; fall back to the current month."""
        if raw:
                try:
                        year, month = raw.split("-")
                        year, month = int(year), int(month)
                        if 1 <= month <= 12:
                                return year, month
                except (ValueError, TypeError):
                        pass
        today = date.today()
        return today.year, today.month


def _shift_month(year, month, delta):
        index = year * 12 + (month - 1) + delta
        return index // 12, index % 12 + 1


def _build_calendar(requests, year, month):
        """Build a Sunday-first month grid with per-day request statuses."""
        statuses_by_date = defaultdict(list)
        for req in requests:
                statuses_by_date[req.entry_date].append(req.status)
        cal = _calendar.Calendar(firstweekday=6)  # Sunday first (Brazilian convention)
        grid = []
        for week in cal.monthdatescalendar(year, month):
                row = []
                for day in week:
                        row.append({
                                "day": day,
                                "in_month": day.month == month,
                                "statuses": statuses_by_date.get(day, []),
                                "is_future": day >= date.today(),
                        })
                grid.append(row)
        prev_y, prev_m = _shift_month(year, month, -1)
        next_y, next_m = _shift_month(year, month, +1)
        label = f"{_MONTH_NAMES[month - 1]} {year}"
        return grid, f"{prev_y:04d}-{prev_m:02d}", f"{next_y:04d}-{next_m:02d}", label


def _choose_journey(uow):
        user = uow.users.get_user_by_id(current_user.id)
        if user.work_schedule:
                return redirect(url_for("dashboard"))
        journeys = services.list_journey_types(uow)
        if not journeys:
                flash("Nenhuma jornada disponível. Por favor, crie uma jornada primeiro.", "warning")
                return redirect(url_for("manage_journeys"))
        if request.method == "POST":
                _apply_journey_selection(uow, user)
        return render_template("set_schedule.html", employee=user, journeys=journeys, self_select=True)


def _apply_journey_selection(uow, user):
        journey_id = request.form.get("journey_id")
        if not journey_id:
                flash("Por favor, selecione uma jornada.", "warning")
                return
        journey = services.get_journey_type(uow, int(journey_id))
        if journey:
                services.set_work_schedule(
                        uow, current_user.id, current_user.id,
                        journey.expected_arrival,
                        journey.expected_lunch_start,
                        journey.expected_lunch_end,
                        journey.expected_departure,
                        journey.tolerance_minutes,
                )
                flash("Jornada de trabalho selecionada com sucesso!", "success")


def _save_profile(user_id, form):
        uow = new_uow()
        services.update_user_profile(
                uow,
                user_id,
                form.registration_number.data,
                form.cpf.data,
                form.department.data,
                form.position.data,
                form.secretariat.data,
                form.full_name.data,
                birth_date=form.birth_date.data,
        )


def _render_profile(uow):
        user = uow.users.get_user_by_id(current_user.id)
        if request.method == "POST":
                return _apply_profile_post(uow, user)
        return render_template("profile.html", user=user)


def _apply_profile_post(uow, user):
        try:
                _update_own_profile(uow, user)
                flash("Perfil atualizado!", "success")
                return redirect(url_for("dashboard"))
        except ValueError as error:
                message = str(error)
                if "already exists" in message:
                        message = "Este e-mail já está em uso por outro usuário."
                flash(message, "danger")
                return render_template("profile.html", user=user)


def _update_own_profile(uow, user):
        email = request.form.get("email")
        password = request.form.get("password") or None
        email_notifications = bool(request.form.get("email_notifications"))
        services.update_credentials(uow, current_user.id, email, password, email_notifications)
        if current_user.role in ADMIN_ROLES:
                _update_professional_profile(uow, user)


def _update_professional_profile(uow, user):
        services.update_user_profile(
                uow,
                current_user.id,
                request.form.get("registration_number"),
                request.form.get("cpf"),
                request.form.get("department"),
                request.form.get("position"),
                request.form.get("secretariat"),
                request.form.get("full_name"),
                start_analysis_date=_analysis_date(),
                birth_date=_birth_date(),
        )


def _analysis_date():
        raw = request.form.get("start_analysis_date")
        return parse_date_arg(raw) if raw else None


def _birth_date():
        raw = request.form.get("birth_date")
        return parse_date_arg(raw) if raw else None


def _entry_for(user, target_date):
        return next((entry for entry in user.time_entries if entry.entry_date == target_date), None)


def _recent_entries(user, start_date, end_date):
        entries = sorted(user.time_entries, key=lambda entry: entry.entry_date, reverse=True)
        if start_date and end_date:
                return [entry for entry in entries if start_date <= entry.entry_date <= end_date]
        if start_date:
                return [entry for entry in entries if entry.entry_date == start_date]
        if end_date:
                return [entry for entry in entries if entry.entry_date == end_date]
        return entries[:RECENT_ENTRIES_DEFAULT_COUNT]


def _minutes_between(t1, t2):
        if not t1 or not t2:
                return 0
        return int((datetime.combine(date.min, t2) - datetime.combine(date.min, t1)).total_seconds() / MINUTES_PER_HOUR)


def _expected_daily(schedule):
        if not schedule:
                return 0
        return _minutes_between(schedule.expected_arrival, schedule.expected_lunch_start) + _minutes_between(schedule.expected_lunch_end, schedule.expected_departure)


def _saldo_dia(ponto_hoje, expected_daily, authorized_extra=0):
        if not ponto_hoje:
                return 0
        raw = ponto_hoje.worked_minutes - expected_daily
        if raw > 0:
                return min(raw, max(0, int(authorized_extra or 0)))
        return raw


def _authorized_extra_today(ponto_hoje, extra_hours_requests, today):
        approved = sum(
                max(0, int(request.authorized_minutes or 0))
                for request in extra_hours_requests
                if request.entry_date == today and request.status == CORRECTION_STATUS_APPROVED
        )
        on_ponto = max(0, int(getattr(ponto_hoje, "authorized_extra_minutes", 0) or 0)) if ponto_hoje else 0
        return max(approved, on_ponto)


def _unauthorized_extra(ponto_hoje, expected_daily, authorized_extra):
        if not ponto_hoje:
                return 0
        raw = ponto_hoje.worked_minutes - expected_daily
        return max(0, raw - max(0, int(authorized_extra or 0)))


def _sched_data(schedule):
        if not schedule:
                return None
        return {
                "expected_arrival": schedule.expected_arrival.strftime(TIME_FORMAT),
                "expected_lunch_start": schedule.expected_lunch_start.strftime(TIME_FORMAT) if schedule.expected_lunch_start else None,
                "expected_lunch_end": schedule.expected_lunch_end.strftime(TIME_FORMAT) if schedule.expected_lunch_end else None,
                "expected_departure": schedule.expected_departure.strftime(TIME_FORMAT),
                "has_lunch_break": schedule.has_lunch_break,
        }


def _last_clock_time(ponto_hoje):
        if not ponto_hoje:
                return None
        times = [ponto_hoje.departure, ponto_hoje.lunch_end, ponto_hoje.lunch_start, ponto_hoje.arrival]
        return next((value.strftime("%H:%M:%S") for value in times if value is not None), None)


def _maps_url(ponto_hoje):
        if not ponto_hoje or not ponto_hoje.location_data:
                return None
        locations = ponto_hoje.location_data.split("|")
        last_loc = locations[-1].split(":")[-1].strip()
        return get_maps_url(last_loc)


def _save_note(user_id, entry_date, notes):
        uow = new_uow()
        with uow:
                user = uow.users.get_user_by_id(user_id)
                entry = _entry_for(user, entry_date)
                if entry:
                        entry.notes = notes
                        uow.commit()
                        flash("Nota atualizada com sucesso.", "success")
                else:
                        flash("Registro não encontrado.", "warning")


def _report_date(name):
        value = request.args.get(name)
        return parse_date(value)


def _send_report(user_id, start_date, end_date):
        uow = new_uow()
        excel_file = services.generate_excel_report(uow, user_id, start_date, end_date)
        emp_name = _employee_slug(uow, user_id)
        filename = f"relatorio_{emp_name}_{_date_slug(start_date, 'inicio')}_{_date_slug(end_date, 'fim')}.xlsx"
        return send_file(
                excel_file,
                as_attachment=True,
                download_name=filename,
                mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )


def _employee_slug(uow, user_id):
        with uow:
                user = uow.users.get_user_by_id(user_id)
                if user and user.profile:
                        return (user.profile.full_name or "funcionario").replace(" ", "_").lower()
        return "funcionario"


def _date_slug(value, fallback):
        return value.strftime("%Y%m%d") if value else fallback
