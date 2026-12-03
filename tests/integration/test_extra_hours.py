"""Integration tests for the month-end extra-hours approval flow.

Overtime is recorded normally and clock-outs after the scheduled departure are
always accepted. When a month closes, its positive net balance (the excess) must
be approved by a superior before it stays in the bank of hours. Negative months
always carry over in full, and an unapproved excess is discarded.
"""
from datetime import date, time
from unittest.mock import patch

import pytest
from sqlalchemy import select
from werkzeug.security import generate_password_hash

from src.domain.model import DailyPonto, ExtraHoursRequest, Team, User, month_raw_balance
from src.entrypoints.flask_app import app
from src.service_layer import services
from src.service_layer.unit_of_work import SqlAlchemyUnitOfWork


@pytest.fixture
def client(session_factory):
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    patcher = patch("src.entrypoints.flask_app.process_daily_absences", lambda uow: None)
    patcher.start()
    with patch("src.entrypoints.flask_app.SqlAlchemyUnitOfWork", lambda: SqlAlchemyUnitOfWork(session_factory)):
        with app.test_client() as test_client:
            yield test_client
    patcher.stop()


def _make_team_with_lead(uow, lead_id):
    with uow:
        team = Team(name=f"extra_team_{lead_id}", lead_user_id=lead_id)
        uow.session.add(team)
        uow.commit()
        return team.team_id


def _create_user(uow, email, role="employee", team_id=None):
    with uow:
        user = User(email=email, password_hash=generate_password_hash("pass"), role=role, team_id=team_id)
        uow.session.add(user)
        uow.commit()
        services.set_work_schedule(uow, user.user_id, user.user_id, time(8, 0), time(12, 0), time(13, 0), time(17, 0))
        uow.commit()
        return user.user_id


def _login(client, uid):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(uid)


def _manager_and_employee(uow, suffix):
    mgr = _create_user(uow, f"mgr_extra_{suffix}@test.com", role="manager")
    team_id = _make_team_with_lead(uow, mgr)
    with uow:
        uow.users.get_user_by_id(mgr).team_id = team_id
    emp = _create_user(uow, f"emp_extra_{suffix}@test.com", team_id=team_id)
    return mgr, emp


def _add_ponto(uow, employee_id, entry_date, departure=time(18, 0)):
    with uow:
        user = uow.users.get_user_by_id(employee_id)
        user.time_entries.append(DailyPonto(
            user_id=employee_id,
            entry_date=entry_date,
            arrival=time(8, 0),
            lunch_start=time(12, 0),
            lunch_end=time(13, 0),
            departure=departure,
        ))
        uow.commit()


def test_employee_requests_month_and_manager_approves(client, uow):
    mgr, emp = _manager_and_employee(uow, "approve")
    _add_ponto(uow, emp, date(2026, 5, 11))

    _login(client, emp)
    response = client.post("/extra-hours", data={
        "month": "2026-05",
        "reason": "Fechamento mensal",
    }, follow_redirects=False)
    assert response.status_code == 302

    with uow:
        request = uow.session.execute(select(ExtraHoursRequest)).scalars().one()
        assert request.user_id == emp
        assert request.superior_id == mgr
        assert request.status == "pending"
        assert request.entry_date == date(2026, 5, 31)
        assert request.requested_minutes == 60
        request_id = request.request_id
        assert uow.users.get_user_by_id(emp).total_balance == 0

    _login(client, mgr)
    response = client.post(f"/extra-hours/{request_id}/review", data={"action": "approve"}, follow_redirects=False)
    assert response.status_code == 302

    with uow:
        request = uow.session.execute(
            select(ExtraHoursRequest).where(ExtraHoursRequest.request_id == request_id)
        ).scalar_one()
        assert request.status == "approved"
        assert request.authorized_minutes == 60
        # The approved month keeps its 60 minutes of positive excess.
        assert uow.users.get_user_by_id(emp).total_balance == 60


def test_manager_can_authorize_a_month_directly_via_route(client, uow):
    mgr, emp = _manager_and_employee(uow, "direct")
    _add_ponto(uow, emp, date(2026, 5, 11))

    _login(client, mgr)
    response = client.post(f"/manager/authorize-extra-hours/{emp}", data={
        "month": "2026-05",
        "hours": "0.5",
        "reason": "Demanda urgente",
    }, follow_redirects=False)
    assert response.status_code == 302

    with uow:
        request = uow.session.execute(select(ExtraHoursRequest)).scalars().one()
        assert request.status == "approved"
        assert request.authorized_minutes == 30
        assert request.reason == "Demanda urgente"
        # The month earned 60 minutes, but only 30 were authorized.
        assert uow.users.get_user_by_id(emp).total_balance == 30


def test_manager_can_authorize_the_whole_month_by_omitting_hours(client, uow):
    mgr, emp = _manager_and_employee(uow, "whole")
    _add_ponto(uow, emp, date(2026, 5, 11))

    _login(client, mgr)
    response = client.post(f"/manager/authorize-extra-hours/{emp}", data={
        "month": "2026-05",
        "reason": "Fechamento aprovado",
    }, follow_redirects=False)
    assert response.status_code == 302

    with uow:
        request = uow.session.execute(select(ExtraHoursRequest)).scalars().one()
        assert request.status == "approved"
        assert request.authorized_minutes == 60
        assert uow.users.get_user_by_id(emp).total_balance == 60


def test_pending_requests_include_direct_superior_without_team(uow):
    mgr = _create_user(uow, "mgr_extra_no_team@test.com", role="manager")
    team_id = _make_team_with_lead(uow, mgr)
    emp = _create_user(uow, "emp_extra_no_team@test.com", team_id=team_id)
    _add_ponto(uow, emp, date(2026, 5, 15))
    services.create_extra_hours_request(uow, emp, date(2026, 5, 1), "Suporte")

    with uow:
        pending = services.list_pending_extra_hours(uow, mgr)
        assert [request.user_id for request in pending] == [emp]


def test_manager_extra_hours_panel_and_dashboard_render(client, uow):
    mgr, emp = _manager_and_employee(uow, "render")
    _add_ponto(uow, emp, date(2026, 5, 12))
    services.create_extra_hours_request(uow, emp, date(2026, 5, 1), "Inventário")

    _login(client, mgr)
    panel = client.get("/extra-hours")
    assert panel.status_code == 200
    assert "Autorizações de Horas Extras".encode("utf-8") in panel.data

    dashboard = client.get("/management")
    assert dashboard.status_code == 200
    assert "Horas Extras Pendentes".encode("utf-8") in dashboard.data


def test_clock_out_after_scheduled_departure_is_recorded(uow):
    mgr, emp = _manager_and_employee(uow, "clockout")
    entry_date = date(2026, 5, 13)

    stages = [
        ("arrival", time(8, 0)),
        ("lunch_start", time(12, 0)),
        ("lunch_end", time(13, 0)),
        ("departure", time(18, 0)),
    ]
    for stage, moment in stages:
        with patch("src.service_layer.clock_service._brazil_now", return_value=(moment, entry_date)):
            services.clock_in_out(uow, emp, stage=stage)

    with uow:
        user = uow.users.get_user_by_id(emp)
        ponto = next(entry for entry in user.time_entries if entry.entry_date == entry_date)
        assert ponto.departure == time(18, 0)
        assert month_raw_balance(user, 2026, 5) == 60
        # The month is closed and still unapproved, so the excess is not banked.
        assert user.total_balance == 0


def test_rejected_month_does_not_authorize_time(client, uow):
    mgr, emp = _manager_and_employee(uow, "reject")
    _add_ponto(uow, emp, date(2026, 5, 14))
    services.create_extra_hours_request(uow, emp, date(2026, 5, 1), "Retrabalho")
    with uow:
        request_id = uow.session.execute(select(ExtraHoursRequest)).scalars().one().request_id

    _login(client, mgr)
    response = client.post(f"/extra-hours/{request_id}/review", data={
        "action": "reject",
        "reviewer_notes": "Não houve autorização prévia.",
    }, follow_redirects=False)
    assert response.status_code == 302

    with uow:
        request = uow.session.execute(
            select(ExtraHoursRequest).where(ExtraHoursRequest.request_id == request_id)
        ).scalar_one()
        assert request.status == "rejected"
        assert request.authorized_minutes is None
        user = uow.users.get_user_by_id(emp)
        assert user.total_balance == 0


def test_closed_month_without_approval_creates_pending_request(uow):
    mgr, emp = _manager_and_employee(uow, "auto")
    _add_ponto(uow, emp, date(2026, 5, 18))

    services.ensure_month_end_requests(uow, emp)

    with uow:
        request = uow.session.execute(select(ExtraHoursRequest)).scalars().one()
        assert request.user_id == emp
        assert request.superior_id == mgr
        assert request.status == "pending"
        assert request.entry_date == date(2026, 5, 31)
        assert request.requested_minutes == 60
