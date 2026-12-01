import pytest
from unittest.mock import patch
from datetime import time, date
from src.entrypoints.flask_app import app
from src.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from src.service_layer import services
from src.domain.model import User, JourneyType, DailyPonto, PontoStatus, Team
from werkzeug.security import generate_password_hash
from sqlalchemy import select


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def client(session_factory):
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False

    # Prevent before_request absence processor from interfering with tests
    patcher = patch("src.entrypoints.flask_app.process_daily_absences", lambda uow: None)
    patcher.start()

    with patch("src.entrypoints.flask_app.SqlAlchemyUnitOfWork", lambda: SqlAlchemyUnitOfWork(session_factory)):
        with app.test_client() as c:
            yield c

    patcher.stop()


@pytest.fixture
def db(uow):
    """Provide raw uow access and ensure cleanup."""
    yield uow


# ---------------------------------------------------------------------------
# Helper: create user directly in DB
# ---------------------------------------------------------------------------

def _default_team(uow):
    """Return the id of a singleton per-test team so managers/users stay scoped together."""
    with uow:
        team = uow.session.execute(select(Team).where(Team.name == "__route_default__")).scalar_one_or_none()
        if team is None:
            team = Team(name="__route_default__")
            uow.session.add(team)
            uow.commit()
        return team.team_id


def _create_user(uow, email, role="employee", password="pass",
                 complete_profile=False, with_schedule=False):
    with uow:
        user = User(email=email, password_hash=generate_password_hash(password), role=role)
        uow.session.add(user)
        uow.commit()
        uid = user.user_id
        user.team_id = _default_team(uow)
        uow.commit()

        if complete_profile:
            services.update_user_profile(
                uow, uid, "", "", "IT", "Dev", "SMDCTI", "Test User"
            )

        if with_schedule:
            services.set_work_schedule(
                uow, uid, uid,
                time(8, 0), time(12, 0), time(13, 0), time(17, 0)
            )
            uow.commit()

        return uid


def _login(client, uid):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(uid)


def _create_journey(uow, name="Jornada Teste"):
    with uow:
        jt = JourneyType(
            name=name,
            expected_arrival=time(8, 0),
            expected_lunch_start=time(12, 0),
            expected_lunch_end=time(13, 0),
            expected_departure=time(17, 0),
            tolerance_minutes=15,
        )
        uow.session.add(jt)
        uow.commit()
        return jt.journey_id


# ===================================================================
# 1. PUBLIC ROUTES  (no authentication required)
# ===================================================================

class TestPublicRoutes:
    def test_index(self, client):
        r = client.get("/")
        assert r.status_code == 200

    def test_login_page(self, client):
        r = client.get("/login")
        assert r.status_code == 200

    def test_forgot_password_page(self, client):
        r = client.get("/forgot-password")
        assert r.status_code == 200

    def test_favicon(self, client):
        r = client.get("/favicon.ico")
        assert r.status_code == 200


# ===================================================================
# 2. PROTECTED ROUTES – UNAUTHENTICATED  (should redirect to login)
# ===================================================================

class TestProtectedRoutesUnauthenticated:
    def test_dashboard_redirects(self, client):
        r = client.get("/dashboard", follow_redirects=False)
        assert r.status_code == 302

    def test_profile_redirects(self, client):
        r = client.get("/profile", follow_redirects=False)
        assert r.status_code == 302

    def test_choose_journey_redirects(self, client):
        r = client.get("/choose-journey", follow_redirects=False)
        assert r.status_code == 302

    def test_complete_profile_redirects(self, client):
        r = client.get("/complete-profile", follow_redirects=False)
        assert r.status_code == 302

    def test_register_redirects(self, client):
        r = client.get("/register", follow_redirects=False)
        assert r.status_code == 302

    def test_management_redirects(self, client):
        r = client.get("/management", follow_redirects=False)
        assert r.status_code == 302


# ===================================================================
# 3. EMPLOYEE ROUTES  (authenticated as employee)
# ===================================================================

class TestEmployeeRoutes:
    def test_dashboard_employee(self, client, uow):
        uid = _create_user(uow, "emp_dash@test.com", complete_profile=True, with_schedule=True)
        _login(client, uid)
        r = client.get("/dashboard", follow_redirects=False)
        if r.status_code != 200:
            print(f"DASHBOARD REDIRECT: {r.status_code} -> {r.headers.get('Location')}")
            # Check if has_schedule is True
            with client.session_transaction() as sess:
                from flask_login import current_user
                print(f"current_user id: {sess.get('_user_id')}")
        assert r.status_code == 200

    def test_dashboard_renders_future_justification_calendar(self, client, uow):
        uid = _create_user(uow, "emp_cal@test.com", complete_profile=True, with_schedule=True)
        _login(client, uid)
        body = client.get("/dashboard").data.decode("utf-8")
        assert "Justificativas de Falta/Atraso" in body
        assert "calendar-table" in body

    def test_dashboard_calendar_month_navigation(self, client, uow):
        uid = _create_user(uow, "emp_cal_month@test.com", complete_profile=True, with_schedule=True)
        _login(client, uid)
        body = client.get("/dashboard?month=2026-07").data.decode("utf-8")
        assert "Julho 2026" in body

    def test_dashboard_redirects_to_complete_profile(self, client, uow):
        uid = _create_user(uow, "emp_noprofile@test.com")
        _login(client, uid)
        r = client.get("/dashboard", follow_redirects=False)
        assert r.status_code == 302

    def test_dashboard_redirects_to_choose_journey(self, client, uow):
        uid = _create_user(uow, "emp_nosched@test.com", complete_profile=True)
        _login(client, uid)
        r = client.get("/dashboard", follow_redirects=False)
        assert r.status_code == 302

    def test_profile_page(self, client, uow):
        uid = _create_user(uow, "emp_prof@test.com")
        _login(client, uid)
        r = client.get("/profile")
        assert r.status_code == 200

    def test_complete_profile_renders(self, client, uow):
        uid = _create_user(uow, "emp_cp@test.com")
        _login(client, uid)
        r = client.get("/complete-profile")
        assert r.status_code == 200

    def test_update_note_success_redirects(self, client, uow):
        uid = _create_user(uow, "emp_note@test.com")
        _login(client, uid)
        r = client.post(
            "/update-note",
            data={"entry_date": "2026-09-01", "notes": "justificativa"},
            follow_redirects=False,
        )
        assert r.status_code == 302

    def test_choose_journey_renders(self, client, uow):
        _create_journey(uow)
        uid = _create_user(uow, "emp_cj@test.com", complete_profile=True)
        _login(client, uid)
        r = client.get("/choose-journey")
        assert r.status_code == 200
        assert b"Jornada Teste" in r.data


# ===================================================================
# 4. MANAGER ROUTES  (authenticated as manager)
# ===================================================================

class TestManagerRoutes:
    def test_register_page(self, client, uow):
        uid = _create_user(uow, "mgr_reg@test.com", role="manager")
        _login(client, uid)
        r = client.get("/register")
        assert r.status_code == 200

    def test_management_panel(self, client, uow):
        uid = _create_user(uow, "mgr_mgmt@test.com", role="manager")
        _login(client, uid)
        r = client.get("/management")
        assert r.status_code == 200

    def test_journey_types_page(self, client, uow):
        _create_journey(uow)
        uid = _create_user(uow, "mgr_jt@test.com", role="manager")
        _login(client, uid)
        r = client.get("/manager/journey-types")
        assert r.status_code == 200
        assert b"Jornada Teste" in r.data

    def test_edit_journey_page(self, client, uow):
        jid = _create_journey(uow)
        uid = _create_user(uow, "mgr_editj@test.com", role="manager")
        _login(client, uid)
        r = client.get(f"/manager/edit-journey/{jid}")
        assert r.status_code == 200
        assert b"Jornada Teste" in r.data

    def test_get_journey_json(self, client, uow):
        jid = _create_journey(uow)
        uid = _create_user(uow, "mgr_getj@test.com", role="manager")
        _login(client, uid)
        r = client.get(f"/manager/get-journey/{jid}")
        assert r.status_code == 200
        assert r.is_json
        data = r.get_json()
        assert data["arrival"] == "08:00"
        assert data["departure"] == "17:00"

    def test_set_schedule_page(self, client, uow):
        _create_journey(uow)
        mgr_id = _create_user(uow, "mgr_ss@test.com", role="manager")
        emp_id = _create_user(uow, "emp_ss@test.com")
        _login(client, mgr_id)
        r = client.get(f"/manager/set-schedule/{emp_id}")
        assert r.status_code == 200

    def test_view_employee_logs(self, client, uow):
        mgr_id = _create_user(uow, "mgr_logs@test.com", role="manager")
        emp_id = _create_user(uow, "emp_logs@test.com")
        _login(client, mgr_id)
        r = client.get(f"/manager/view-logs/{emp_id}")
        assert r.status_code == 200

    def test_edit_employee_page(self, client, uow):
        mgr_id = _create_user(uow, "mgr_ee@test.com", role="manager")
        emp_id = _create_user(uow, "emp_ee@test.com", complete_profile=True)
        _login(client, mgr_id)
        r = client.get(f"/manager/edit-employee/{emp_id}")
        assert r.status_code == 200

    def test_archived_justifications(self, client, uow):
        mgr_id = _create_user(uow, "mgr_aj@test.com", role="manager")
        _login(client, mgr_id)
        r = client.get("/manager/archived-justifications")
        assert r.status_code == 200


# ===================================================================
# 5. ADMIN / GESTOR ROUTES
# ===================================================================

class TestAdminRoutes:
    def test_admin_settings(self, client, uow):
        uid = _create_user(uow, "adm_set@test.com", role="admin")
        _login(client, uid)
        r = client.get("/admin/settings")
        assert r.status_code == 200

    def test_audit_logs(self, client, uow):
        uid = _create_user(uow, "adm_audit@test.com", role="admin")
        _login(client, uid)
        r = client.get("/admin/audit-logs")
        assert r.status_code == 200

    def test_gestor_can_access_settings(self, client, uow):
        uid = _create_user(uow, "gest_set@test.com", role="gestor")
        _login(client, uid)
        r = client.get("/admin/settings")
        assert r.status_code == 200


# ===================================================================
# 6. ROLE-BASED ACCESS CONTROL  (employee accessing manager routes)
# ===================================================================

class TestAccessControl:
    def test_employee_cannot_access_management(self, client, uow):
        uid = _create_user(uow, "emp_nomgmt@test.com")
        _login(client, uid)
        r = client.get("/management", follow_redirects=False)
        assert r.status_code == 302

    def test_employee_cannot_access_journey_types(self, client, uow):
        uid = _create_user(uow, "emp_nojt@test.com")
        _login(client, uid)
        r = client.get("/manager/journey-types", follow_redirects=False)
        assert r.status_code == 302

    def test_employee_cannot_access_admin_settings(self, client, uow):
        uid = _create_user(uow, "emp_noadm@test.com")
        _login(client, uid)
        r = client.get("/admin/settings", follow_redirects=False)
        assert r.status_code == 302

    def test_employee_cannot_access_register(self, client, uow):
        uid = _create_user(uow, "emp_noreg@test.com")
        _login(client, uid)
        r = client.get("/register", follow_redirects=False)
        assert r.status_code == 302


# ===================================================================
# 7. PASSWORD RESET FLOW
# ===================================================================

class TestPasswordReset:
    def test_reset_password_page_invalid_token(self, client):
        r = client.get("/reset-password/invalid-token", follow_redirects=True)
        assert r.status_code == 200

    def test_reset_password_page_valid_token(self, client, uow):
        from src.service_layer import token_service
        from src.config import TOKEN_KIND_RESET
        services.register_user(uow, "reset@test.com", "oldpass")
        with uow:
            user = uow.users.get_user_by_email("reset@test.com")
            token = token_service.issue_token(uow, user.user_id, TOKEN_KIND_RESET, 3600)
        r = client.get(f"/reset-password/{token}")
        assert r.status_code == 200


# ===================================================================
# 8. ABSENCES CARD  (only MISSING + manager-note logs, dismiss/delete)
# ===================================================================

def _add_ponto(uow, user_id, entry_date, status=PontoStatus.MISSING, manager_notes=None, notes=None):
    with uow:
        user = uow.users.get_user_by_id(user_id)
        ponto = DailyPonto(
            user_id=user_id,
            entry_date=entry_date,
            status=status,
            manager_notes=manager_notes,
            notes=notes,
        )
        user.time_entries.append(ponto)
        uow.commit()
        return user_id


def _create_manager(uow):
    return _create_user(uow, "mgr_card@test.com", role="manager")


class TestAbsencesCard:
    def test_card_only_shows_missing_and_user_notes(self, client, uow):
        mgr = _create_manager(uow)
        emp = _create_user(uow, "emp_card@test.com", complete_profile=True, with_schedule=True)
        _add_ponto(uow, emp, date(2026, 5, 4), status=PontoStatus.MISSING)
        _add_ponto(uow, emp, date(2026, 5, 5), status=PontoStatus.LATE, notes="sem nota")
        _add_ponto(uow, emp, date(2026, 5, 6), status=PontoStatus.ON_TIME, manager_notes="Atestado")
        _add_ponto(uow, emp, date(2026, 5, 7), status=PontoStatus.DISMISSED)
        _add_ponto(uow, emp, date(2026, 5, 8), status=PontoStatus.CORRECTED)
        _login(client, mgr)
        body = client.get("/management").data.decode("utf-8")
        assert "04/05/2026" in body
        assert "05/05/2026" in body
        assert "sem nota" in body
        assert "06/05/2026" not in body
        assert "07/05/2026" not in body
        assert "08/05/2026" not in body

    def test_archive_dismisses_note_entry(self, client, uow):
        mgr = _create_manager(uow)
        emp = _create_user(uow, "emp_arch@test.com", complete_profile=True, with_schedule=True)
        _add_ponto(uow, emp, date(2026, 5, 10), status=PontoStatus.MISSING, notes="Atestado Influenza")
        _login(client, mgr)
        client.post(f"/manager/archive-justification/{emp}/{date(2026, 5, 10)}")
        body = client.get("/management").data.decode("utf-8")
        assert "10/05/2026" not in body

    def test_delete_removes_entry(self, client, uow):
        mgr = _create_manager(uow)
        emp = _create_user(uow, "emp_del@test.com", complete_profile=True, with_schedule=True)
        _add_ponto(uow, emp, date(2026, 5, 12), status=PontoStatus.MISSING)
        _login(client, mgr)
        client.post(f"/manager/delete-ponto/{emp}/{date(2026, 5, 12)}")
        body = client.get("/management").data.decode("utf-8")
        assert "12/05/2026" not in body

    def test_bulk_delete_removes_multiple_entries(self, client, uow):
        mgr = _create_manager(uow)
        emp1 = _create_user(uow, "emp_bdel1@test.com", complete_profile=True, with_schedule=True)
        emp2 = _create_user(uow, "emp_bdel2@test.com", complete_profile=True, with_schedule=True)
        _add_ponto(uow, emp1, date(2026, 6, 1), status=PontoStatus.MISSING)
        _add_ponto(uow, emp2, date(2026, 6, 2), status=PontoStatus.MISSING)
        _login(client, mgr)
        r = client.post(
            "/manager/bulk-delete-ponto",
            data={"items": [f"{emp1}:{date(2026, 6, 1)}", f"{emp2}:{date(2026, 6, 2)}"]},
        )
        assert r.status_code == 302
        body = client.get("/management").data.decode("utf-8")
        assert "01/06/2026" not in body
        assert "02/06/2026" not in body

    def test_bulk_archive_dismisses_multiple_entries(self, client, uow):
        mgr = _create_manager(uow)
        emp1 = _create_user(uow, "emp_barch1@test.com", complete_profile=True, with_schedule=True)
        emp2 = _create_user(uow, "emp_barch2@test.com", complete_profile=True, with_schedule=True)
        _add_ponto(uow, emp1, date(2026, 6, 3), status=PontoStatus.MISSING, notes="Atestado A")
        _add_ponto(uow, emp2, date(2026, 6, 4), status=PontoStatus.MISSING, notes="Atestado B")
        _login(client, mgr)
        r = client.post(
            "/manager/bulk-archive-justification",
            data={"items": [f"{emp1}:{date(2026, 6, 3)}", f"{emp2}:{date(2026, 6, 4)}"]},
        )
        assert r.status_code == 302
        body = client.get("/management").data.decode("utf-8")
        assert "03/06/2026" not in body
        assert "04/06/2026" not in body

    def test_bulk_action_requires_selection(self, client, uow):
        mgr = _create_manager(uow)
        _login(client, mgr)
        r = client.post("/manager/bulk-delete-ponto", data={}, follow_redirects=True)
        assert r.status_code == 200


# ===================================================================
# 9. AUDIT LOGS PAGE
# ===================================================================

class TestAuditLogsPage:
    def test_audit_logs_show_rows_without_filters(self, client, uow):
        admin = _create_user(uow, "adm_audit@test.com", role="admin")
        with uow:
            uow.record_action(admin, "DELETE_PONTO", target_id=1, details="Registro de auditoria de teste")
            uow.commit()
        _login(client, admin)
        r = client.get("/admin/audit-logs")
        assert r.status_code == 200
        body = r.data.decode("utf-8")
        assert "Registro de auditoria de teste" in body
        assert "Utilize os filtros" not in body

    def test_audit_logs_actor_filter_present(self, client, uow):
        admin = _create_user(uow, "adm_audit2@test.com", role="admin")
        _login(client, admin)
        r = client.get("/admin/audit-logs")
        assert r.status_code == 200
        assert b"actor_search" in r.data


# ===================================================================
# 10. ATTESTATION (LANÇAR ATESTADO) & FACULTATIVO
# ===================================================================

class TestAttestation:
    def test_full_day_attestation_keeps_dismissed_log(self, client, uow):
        mgr = _create_manager(uow)
        emp = _create_user(uow, "emp_att_full@test.com", complete_profile=True, with_schedule=True)
        _add_ponto(uow, emp, date(2026, 5, 15), status=PontoStatus.MISSING)
        _login(client, mgr)
        r = client.post(
            f"/manager/add-attestation/{emp}",
            data={"start_date": "2026-05-15", "end_date": "2026-05-15", "cid": "J06"},
        )
        assert r.status_code == 302
        with uow:
            user = uow.users.get_user_by_id(emp)
            ponto = next(p for p in user.time_entries if p.entry_date == date(2026, 5, 15))
            assert ponto.status == PontoStatus.DISMISSED
            assert ponto.excused_minutes == 0
            assert ponto.manager_notes and "J06" in ponto.manager_notes
            assert user.is_on_attestation(date(2026, 5, 15))
            assert not user.is_on_attestation(date(2026, 5, 16))

    def test_partial_attestation_credits_missed_minutes(self, client, uow):
        mgr = _create_manager(uow)
        emp = _create_user(uow, "emp_att_part@test.com", complete_profile=True, with_schedule=True)
        with uow:
            user = uow.users.get_user_by_id(emp)
            user.time_entries.append(DailyPonto(
                user_id=emp,
                entry_date=date(2026, 5, 13),
                arrival=time(10, 0),
                lunch_start=time(12, 0),
                lunch_end=time(13, 0),
                departure=time(17, 0),
                status=PontoStatus.LATE,
            ))
            uow.commit()
        _login(client, mgr)
        r = client.post(
            f"/manager/add-attestation/{emp}",
            data={
                "start_date": "2026-05-13",
                "end_date": "2026-05-13",
                "cid": "J00",
                "start_time": "09:00",
                "end_time": "11:00",
            },
        )
        assert r.status_code == 302
        with uow:
            user = uow.users.get_user_by_id(emp)
            ponto = next(p for p in user.time_entries if p.entry_date == date(2026, 5, 13))
            assert ponto.status == PontoStatus.DISMISSED
            assert ponto.excused_minutes == 60
            assert ponto.manager_notes and "J00" in ponto.manager_notes
            assert ponto.arrival_late_excused
            assert ponto.arrival_late_reviewed
            assert user.total_balance == -60

    def test_attestation_is_audited(self, client, uow):
        mgr = _create_manager(uow)
        emp = _create_user(uow, "emp_att_audit@test.com", complete_profile=True, with_schedule=True)
        _add_ponto(uow, emp, date(2026, 5, 17), status=PontoStatus.MISSING)
        _login(client, mgr)
        client.post(
            f"/manager/add-attestation/{emp}",
            data={"start_date": "2026-05-17", "end_date": "2026-05-17", "cid": "J02"},
        )
        with uow:
            from sqlalchemy import select
            from src.domain.model import AuditLog
            logs = uow.session.execute(select(AuditLog)).scalars().all()
            assert any(
                log.action == "ADD_ATTESTATION"
                and log.target_id == emp
                and log.details and "J02" in log.details
                for log in logs
            )

    def test_invalid_partial_time_rejected(self, client, uow):
        mgr = _create_manager(uow)
        emp = _create_user(uow, "emp_att_bad@test.com", complete_profile=True, with_schedule=True)
        _login(client, mgr)
        r = client.post(
            f"/manager/add-attestation/{emp}",
            data={
                "start_date": "2026-05-18",
                "end_date": "2026-05-18",
                "cid": "J03",
                "start_time": "11:00",
                "end_time": "09:00",
            },
        )
        assert r.status_code == 302
        with uow:
            user = uow.users.get_user_by_id(emp)
            assert not any(p.entry_date == date(2026, 5, 18) for p in user.time_entries)
            assert not user.is_on_attestation(date(2026, 5, 18))


class TestVacation:
    def test_vacation_keeps_dismissed_logs(self, client, uow):
        mgr = _create_manager(uow)
        emp = _create_user(uow, "vac_emp1@test.com", complete_profile=True, with_schedule=True)
        _add_ponto(uow, emp, date(2026, 5, 25), status=PontoStatus.MISSING)
        _login(client, mgr)
        r = client.post(
            f"/manager/add-vacation/{emp}",
            data={"start_date": "2026-05-25", "end_date": "2026-05-26"},
        )
        assert r.status_code == 302
        with uow:
            user = uow.users.get_user_by_id(emp)
            ponto = next(p for p in user.time_entries if p.entry_date == date(2026, 5, 25))
            assert ponto.status == PontoStatus.DISMISSED
            assert ponto.manager_notes == "Férias"
            assert any(p.entry_date == date(2026, 5, 26) and p.status == PontoStatus.DISMISSED for p in user.time_entries)
            assert user.is_on_vacation(date(2026, 5, 25))


class TestFacultativo:
    def test_full_day_facultativo_dismisses_all_employees(self, client, uow):
        mgr = _create_manager(uow)
        emp1 = _create_user(uow, "fac_emp1@test.com", complete_profile=True, with_schedule=True)
        emp2 = _create_user(uow, "fac_emp2@test.com", complete_profile=True, with_schedule=True)
        _add_ponto(uow, emp1, date(2026, 5, 20), status=PontoStatus.MISSING)
        _add_ponto(uow, emp2, date(2026, 5, 20), status=PontoStatus.LATE)
        _login(client, mgr)
        r = client.post(
            "/manager/add-facultativo",
            data={"start_date": "2026-05-20", "end_date": "2026-05-20", "description": "Aniversário da cidade"},
        )
        assert r.status_code == 302
        with uow:
            for emp_id in (emp1, emp2):
                user = uow.users.get_user_by_id(emp_id)
                ponto = next(p for p in user.time_entries if p.entry_date == date(2026, 5, 20))
                assert ponto.status == PontoStatus.DISMISSED
                assert ponto.manager_notes and "Ponto facultativo" in ponto.manager_notes

    def test_partial_facultativo_credits_missed_minutes(self, client, uow):
        mgr = _create_manager(uow)
        emp = _create_user(uow, "fac_emp_part@test.com", complete_profile=True, with_schedule=True)
        with uow:
            user = uow.users.get_user_by_id(emp)
            user.time_entries.append(DailyPonto(
                user_id=emp,
                entry_date=date(2026, 5, 21),
                arrival=time(10, 0),
                lunch_start=time(12, 0),
                lunch_end=time(13, 0),
                departure=time(17, 0),
                status=PontoStatus.LATE,
            ))
            uow.commit()
        _login(client, mgr)
        r = client.post(
            "/manager/add-facultativo",
            data={
                "start_date": "2026-05-21",
                "end_date": "2026-05-21",
                "description": "Véspera de feriado",
                "start_time": "09:00",
                "end_time": "11:00",
            },
        )
        assert r.status_code == 302
        with uow:
            user = uow.users.get_user_by_id(emp)
            ponto = next(p for p in user.time_entries if p.entry_date == date(2026, 5, 21))
            assert ponto.status == PontoStatus.DISMISSED
            assert ponto.excused_minutes == 60
            assert user.total_balance == -60


# ===================================================================
# WORK TASKS
# ===================================================================

class TestWorkTasks:
    def test_tasks_page_renders_for_employee(self, client, uow):
        uid = _create_user(uow, "emp_wt@test.com", role="employee")
        _login(client, uid)
        r = client.get("/work/tasks")
        assert r.status_code == 200
        assert b"Tarefas" in r.data

    def test_tasks_page_shows_created_task(self, client, uow):
        emp_id = _create_user(uow, "emp_wt2@test.com", role="employee")
        with uow:
            team_id = emp_team = uow.users.get_user_by_id(emp_id).team_id
            from src.service_layer.user_service import register_user
            register_user(uow, "boss_wt@test.com", "pass", "gestor")
            boss = uow.users.get_user_by_email("boss_wt@test.com")
            boss.team_id = emp_team
            uow.commit()
            boss_id = boss.user_id
        with uow:
            from src.service_layer.task_service import create_task
            create_task(uow, boss_id, team_id=team_id, title="Tarefa visível", assignee_id=emp_id)
        _login(client, emp_id)
        r = client.get("/work/tasks")
        assert r.status_code == 200
        assert "Tarefa visível".encode("utf-8") in r.data

    def test_tasks_create_endpoint_manager_only(self, client, uow):
        uid = _create_user(uow, "emp_create@test.com", role="employee")
        _login(client, uid)
        r = client.post("/work/tasks/create", data={"team_id": "1", "title": "X"})
        assert r.status_code == 302

    def test_tasks_page_shows_objective_progress_and_event_link(self, client, uow):
        emp_id = _create_user(uow, "emp_obje@test.com", role="employee")
        with uow:
            team_id = uow.users.get_user_by_id(emp_id).team_id
            from src.service_layer.user_service import register_user
            register_user(uow, "boss_obje@test.com", "pass", "gestor")
            boss = uow.users.get_user_by_email("boss_obje@test.com")
            boss.team_id = team_id
            uow.commit()
            from src.service_layer.task_service import create_task, add_checklist_item
            task_id = create_task(uow, boss.user_id, team_id=team_id, title="Atingir objetivo").task_id
            item_id = add_checklist_item(uow, boss.user_id, task_id, "Passo 1").checklist_item_id
        _login(client, emp_id)
        r = client.get("/work/tasks")
        assert r.status_code == 200
        assert "Checklist".encode("utf-8") in r.data
        assert "0/1".encode("utf-8") in r.data
        assert "progress-bar".encode("utf-8") in r.data

    def test_tasks_page_links_card_to_objective(self, client, uow):
        emp_id = _create_user(uow, "emp_taskokr@test.com", role="employee")
        with uow:
            team_id = uow.users.get_user_by_id(emp_id).team_id
            from src.service_layer.user_service import register_user
            register_user(uow, "boss_taskokr@test.com", "pass", "gestor")
            boss = uow.users.get_user_by_email("boss_taskokr@test.com")
            boss.team_id = team_id
            uow.commit()
            boss_id = boss.user_id
        with uow:
            from src.service_layer.accomplishment_service import create_accomplishment
            from src.service_layer.task_service import create_task
            objective = create_accomplishment(
                uow, boss_id, team_id=team_id, title="Reduzir retrabalho",
                start_date=date(2026, 1, 1),
            )
            objective_id = objective.accomplishment_id
            create_task(
                uow, boss_id, team_id=team_id, title="Mapear causas",
                accomplishment_id=objective_id,
            )
        _login(client, emp_id)
        html = client.get("/work/tasks").data.decode("utf-8")
        assert "Reduzir retrabalho" in html
        assert f"?objective_id={objective_id}" in html
        assert "Filtrar por objetivo (OKR)" in html


# ===================================================================
# WORK ACCOMPLISHMENTS
# ===================================================================

class TestWorkAccomplishments:
    def test_accomplishments_page_renders_for_employee(self, client, uow):
        uid = _create_user(uow, "emp_wa@test.com", role="employee")
        _login(client, uid)
        r = client.get("/work/accomplishments")
        assert r.status_code == 200
        assert "Metas".encode("utf-8") in r.data

    def test_accomplishments_page_shows_created_accomplishment(self, client, uow):
        emp_id = _create_user(uow, "emp_wa2@test.com", role="employee")
        with uow:
            team_id = emp_team = uow.users.get_user_by_id(emp_id).team_id
            from src.service_layer.user_service import register_user
            register_user(uow, "boss_wa@test.com", "pass", "gestor")
            boss = uow.users.get_user_by_email("boss_wa@test.com")
            boss.team_id = emp_team
            uow.commit()
            boss_id = boss.user_id
        with uow:
            from src.service_layer.accomplishment_service import create_accomplishment
            create_accomplishment(
                uow, boss_id, team_id=team_id, title="Conquista visível",
                start_date=date(2026, 1, 1), end_date=date(2026, 1, 31),
            )
        _login(client, emp_id)
        r = client.get("/work/accomplishments")
        assert r.status_code == 200
        assert "Conquista visível".encode("utf-8") in r.data

    def test_accomplishments_create_endpoint_manager_only(self, client, uow):
        uid = _create_user(uow, "emp_wacreate@test.com", role="employee")
        _login(client, uid)
        r = client.post(
            "/work/accomplishments/create",
            data={"team_id": "1", "title": "X", "start_date": "2026-01-01"},
        )
        assert r.status_code == 302

    def test_accomplishments_page_shows_okr_progress_from_kanban(self, client, uow):
        emp_id = _create_user(uow, "emp_waokr@test.com", role="employee")
        with uow:
            team_id = uow.users.get_user_by_id(emp_id).team_id
            from src.service_layer.user_service import register_user
            register_user(uow, "boss_waokr@test.com", "pass", "gestor")
            boss = uow.users.get_user_by_email("boss_waokr@test.com")
            boss.team_id = team_id
            uow.commit()
            boss_id = boss.user_id
        with uow:
            from src.service_layer.accomplishment_service import create_accomplishment
            from src.service_layer.task_service import create_task, add_checklist_item
            objective = create_accomplishment(
                uow, boss_id, team_id=team_id, title="Objetivo com KR",
                start_date=date(2026, 1, 1),
            )
            objective_id = objective.accomplishment_id
            task_id = create_task(
                uow, boss_id, team_id=team_id, title="Iniciativa mensurável",
                accomplishment_id=objective_id,
            ).task_id
            item = add_checklist_item(uow, boss_id, task_id, "Etapa única").checklist_item_id
            from src.service_layer.task_service import toggle_checklist_item
            toggle_checklist_item(uow, boss_id, task_id, item, True)
        _login(client, emp_id)
        html = client.get("/work/accomplishments").data.decode("utf-8")
        assert "Progresso OKR" in html
        assert "Iniciativa mensurável" in html
        assert "Ver no Kanban" in html
        assert f"?objective_id={objective_id}" in html
        assert "1/1 iniciativas concluídas" in html


# ===================================================================
# WORK IDEAS / KAIZEN
# ===================================================================

class TestWorkIdeas:
    def test_ideas_page_renders_for_employee(self, client, uow):
        uid = _create_user(uow, "emp_wi@test.com", role="employee")
        _login(client, uid)
        r = client.get("/work/ideas")
        assert r.status_code == 200
        assert "Ideias".encode("utf-8") in r.data

    def test_ideas_page_shows_created_idea(self, client, uow):
        emp_id = _create_user(uow, "emp_wi2@test.com", role="employee")
        with uow:
            team_id = emp_team = uow.users.get_user_by_id(emp_id).team_id
            from src.service_layer.idea_service import create_idea
            create_idea(uow, emp_id, team_id=team_id, title="Ideia visível", category="idea")
        _login(client, emp_id)
        r = client.get("/work/ideas")
        assert r.status_code == 200
        assert "Ideia visível".encode("utf-8") in r.data

    def test_ideas_page_filters_by_kaizen(self, client, uow):
        uid = _create_user(uow, "emp_wk@test.com", role="employee")
        with uow:
            team_id = uow.users.get_user_by_id(uid).team_id
            from src.service_layer.idea_service import create_idea
            create_idea(uow, uid, team_id=team_id, title="Melhoria kaizen", category="kaizen")
        _login(client, uid)
        r = client.get("/work/ideas?category=kaizen")
        assert r.status_code == 200
        assert "Melhoria kaizen".encode("utf-8") in r.data

    def test_ideas_vote_and_status_endpoints(self, client, uow):
        emp_id = _create_user(uow, "emp_wiv@test.com", role="employee")
        mgr_id = _create_user(uow, "mgr_wiv@test.com", role="manager")
        with uow:
            team_id = uow.users.get_user_by_id(emp_id).team_id
            from src.service_layer.idea_service import create_idea
            idea = create_idea(uow, emp_id, team_id=team_id, title="Votar")
            idea_id = idea.idea_id
        _login(client, emp_id)
        r = client.post(f"/work/ideas/{idea_id}/vote")
        assert r.status_code == 302
        _login(client, mgr_id)
        r = client.post(f"/work/ideas/{idea_id}/status", data={"status": "implemented"})
        assert r.status_code == 302
        with uow:
            from src.domain.model import Idea
            updated = uow.users.get_idea_by_id(idea_id)
            assert updated.status == "implemented"


# ===================================================================
# WORK TEAMS (dashboard roll-ups)
# ===================================================================

class TestWorkTeams:
    def test_teams_page_renders_for_employee(self, client, uow):
        uid = _create_user(uow, "emp_wt_team@test.com", role="employee")
        _login(client, uid)
        r = client.get("/work/teams")
        assert r.status_code == 200
        assert "Times".encode("utf-8") in r.data

    def test_teams_page_shows_own_team_rollup(self, client, uow):
        emp_id = _create_user(uow, "emp_wt_rollup@test.com", role="employee")
        _login(client, emp_id)
        r = client.get("/work/teams")
        assert r.status_code == 200
        assert "Membros".encode("utf-8") in r.data

    def test_teams_page_edit_requires_manager(self, client, uow):
        emp_id = _create_user(uow, "emp_wt_edit@test.com", role="employee")
        _login(client, emp_id)
        r = client.post("/work/teams/1/update", data={"name": "X"})
        assert r.status_code == 302


# ===================================================================
# WORK 5S
# ===================================================================

class TestWorkS5:
    def test_5s_page_renders_for_employee(self, client, uow):
        uid = _create_user(uow, "emp_s5@test.com", role="employee")
        _login(client, uid)
        r = client.get("/work/5s")
        assert r.status_code == 200
        assert "5S".encode("utf-8") in r.data

    def test_5s_page_shows_created_audit(self, client, uow):
        emp_id = _create_user(uow, "emp_s5b@test.com", role="employee")
        with uow:
            team_id = uow.users.get_user_by_id(emp_id).team_id
            from src.service_layer.user_service import register_user
            register_user(uow, "boss_s5@test.com", "pass", "gestor")
            boss = uow.users.get_user_by_email("boss_s5@test.com")
            uow.commit()
            from src.service_layer.s5_service import create_s5_audit
            create_s5_audit(uow, boss.user_id, team_id=team_id, date=date(2026, 1, 10), passed_ids=[0, 1])
        _login(client, emp_id)
        r = client.get("/work/5s")
        assert r.status_code == 200
        assert "10/01/2026".encode("utf-8") in r.data

    def test_5s_create_endpoint_manager_only(self, client, uow):
        emp_id = _create_user(uow, "emp_s5c@test.com", role="employee")
        _login(client, emp_id)
        r = client.post("/work/5s/create", data={"team_id": "1", "date": "2026-01-01"})
        assert r.status_code == 302


# ===================================================================
# WORK CULTURE
# ===================================================================

class TestWorkWiki:
    def test_wiki_page_renders_for_employee(self, client, uow):
        uid = _create_user(uow, "emp_wik@test.com", role="employee")
        _login(client, uid)
        r = client.get("/work/culture/wiki")
        assert r.status_code == 200
        assert "Wiki".encode("utf-8") in r.data

    def test_wiki_create_and_show(self, client, uow):
        emp_id = _create_user(uow, "emp_wikb@test.com", role="employee")
        _login(client, emp_id)
        r = client.post("/work/culture/wiki/create", data={"title": "Guia", "body": "Corpo do guia"})
        assert r.status_code == 302
        r = client.get("/work/culture/wiki")
        assert "Guia".encode("utf-8") in r.data

    def test_wiki_body_renders_markdown(self, client, uow):
        emp_id = _create_user(uow, "emp_wikc@test.com", role="employee")
        _login(client, emp_id)
        body = "# Título\n\n**negrito** e [link](https://exemplo.com)"
        client.post("/work/culture/wiki/create", data={"title": "Md", "body": body})
        r = client.get("/work/culture/wiki")
        assert "<h1>Título</h1>".encode("utf-8") in r.data
        assert "<strong>negrito</strong>".encode("utf-8") in r.data
        assert 'href="https://exemplo.com"'.encode("utf-8") in r.data

    def test_wiki_body_strips_unsafe_html(self, client, uow):
        emp_id = _create_user(uow, "emp_wikd@test.com", role="employee")
        _login(client, emp_id)
        body = "MARCADOR-DESATIVADO<script>alert(1)</script><img src=x onerror=alert(2)>TEXTO"
        client.post("/work/culture/wiki/create", data={"title": "Seg", "body": body})
        r = client.get("/work/culture/wiki")
        assert b'<img src=x onerror=' not in r.data
        assert "<h1>a</h1>".encode("utf-8") not in r.data
        assert "TEXTO".encode("utf-8") in r.data

    def test_wiki_listing_shows_snippet_and_collapsible_full_body(self, client, uow):
        emp_id = _create_user(uow, "emp_wikc2@test.com", role="employee")
        _login(client, emp_id)
        body = "**início** " * 60
        client.post("/work/culture/wiki/create", data={"title": "Longo", "body": body})
        r = client.get("/work/culture/wiki")
        assert "article-snippet".encode("utf-8") in r.data
        assert "Ler mais".encode("utf-8") in r.data
        assert b'class="prose small collapse"' in r.data
        assert "<h1>início</h1>".encode("utf-8") not in r.data


class TestWorkLikes:
    def test_likes_page_renders_for_employee(self, client, uow):
        uid = _create_user(uow, "emp_kud@test.com", role="employee")
        _login(client, uid)
        r = client.get("/work/culture/likes")
        assert r.status_code == 200

    def test_likes_create_and_show(self, client, uow):
        giver = _create_user(uow, "giver_kud@test.com", role="employee")
        receiver = _create_user(uow, "receiver_kud@test.com", role="employee")
        with uow:
            receiver_obj = uow.users.get_user_by_id(receiver)
            team_id = receiver_obj.team_id
        _login(client, giver)
        r = client.post("/work/culture/likes/create", data={"team_id": str(team_id), "receiver_id": str(receiver), "message": "Mandou bem"})
        assert r.status_code == 302
        r = client.get("/work/culture/likes")
        assert "Mandou bem".encode("utf-8") in r.data


class TestWorkEvents:
    def test_events_page_renders_for_employee(self, client, uow):
        uid = _create_user(uow, "emp_evt@test.com", role="employee")
        _login(client, uid)
        r = client.get("/work/culture/events")
        assert r.status_code == 200

    def test_events_create_endpoint_manager_only(self, client, uow):
        emp_id = _create_user(uow, "emp_evtb@test.com", role="employee")
        with uow:
            team_id = uow.users.get_user_by_id(emp_id).team_id
        _login(client, emp_id)
        r = client.post("/work/culture/events/create", data={"team_id": str(team_id), "title": "Roda", "date": "2026-01-01"})
        assert r.status_code == 302


# ===================================================================
# WORK EXEC (executive KPIs)
# ===================================================================

class TestWorkExec:
    def test_exec_page_redirects_for_employee(self, client, uow):
        uid = _create_user(uow, "emp_exec@test.com", role="employee")
        _login(client, uid)
        r = client.get("/work/exec", follow_redirects=False)
        assert r.status_code == 302

    def test_exec_page_renders_for_admin(self, client, uow):
        uid = _create_user(uow, "adm_exec@test.com", role="admin")
        _login(client, uid)
        r = client.get("/work/exec")
        assert r.status_code == 200
        assert "Executivo".encode("utf-8") in r.data

    def test_exec_page_shows_team_data(self, client, uow):
        admin_id = _create_user(uow, "adm_execb@test.com", role="admin")
        with uow:
            team_id = uow.users.get_user_by_id(admin_id).team_id
            from src.service_layer.accomplishment_service import create_accomplishment
            create_accomplishment(uow, admin_id, team_id=team_id, title="Meta boom", start_date=date(2026, 1, 1))
        _login(client, admin_id)
        r = client.get("/work/exec")
        assert r.status_code == 200
        assert "Meta boom".encode("utf-8") not in r.data  # achievements shown in detail page, not overview

    def test_exec_team_detail_renders(self, client, uow):
        admin_id = _create_user(uow, "adm_execc@test.com", role="admin")
        with uow:
            team_id = uow.users.get_user_by_id(admin_id).team_id
            from src.service_layer.accomplishment_service import create_accomplishment
            create_accomplishment(uow, admin_id, team_id=team_id, title="Conquista visível", start_date=date(2026, 1, 1))
        _login(client, admin_id)
        r = client.get(f"/work/exec/{team_id}")
        assert r.status_code == 200
        assert "Conquista visível".encode("utf-8") in r.data


# ===================================================================
# WORKFORCE MODE SWITCH (magic button)
# ===================================================================

class TestWorkforceMode:
    def test_work_page_sets_work_app_mode(self, client, uow):
        uid = _create_user(uow, "emp_mode@test.com", role="employee")
        _login(client, uid)
        r = client.get("/work/tasks")
        assert r.status_code == 200
        assert 'data-app-mode="work"'.encode("utf-8") in r.data

    def test_dashboard_uses_clock_app_mode(self, client, uow):
        uid = _create_user(uow, "emp_modeb@test.com", role="employee")
        _login(client, uid)
        r = client.get("/")
        assert r.status_code in (200, 302)
        if r.status_code == 200:
            assert 'data-app-mode="clock"'.encode("utf-8") in r.data

    def test_work_page_uses_work_palette_regardless_of_stored_override(self, client, uow):
        # Directly visiting a /work/* URL must always render the work palette
        # and nav, even when a "clock" override was persisted to localStorage.
        uid = _create_user(uow, "emp_modec@test.com", role="employee")
        _login(client, uid)
        r = client.get("/work/tasks", headers={"Cookie": "bh_app_mode=clock"})
        assert r.status_code == 200
        assert 'data-app-mode="work"'.encode("utf-8") in r.data

    def test_work_page_nav_is_isolated(self, client, uow):
        # The /work/* pages render only the workforce navigation, not the clock
        # nav (Ponto/Gestão/Times), and show the switch labelled "Voltar ao Ponto".
        uid = _create_user(uow, "emp_moded@test.com", role="employee")
        _login(client, uid)
        r = client.get("/work/tasks")
        assert r.status_code == 200
        html = r.data.decode("utf-8")
        assert "Tarefas" in html
        assert "Executivo" not in html
        assert 'title="Metas"' in html
        assert 'title="5S"' in html
        assert 'title="Equipes"' in html
        assert 'title="Wiki"' in html
        assert 'title="Likes"' in html
        assert 'title="Eventos"' in html
        assert 'title="Executivo"' not in html
        assert 'title="Relatórios"' not in html
        assert ">Voltar ao Ponto<" in html
        assert 'id="appModeSwitch"' in html
        assert "app-mode-switch-track" in html
        assert "app-mode-switch-knob" in html
        assert 'data-mode="work"' in html
        assert ">Atividade<" in html
        assert ">Gestão<" not in html
        assert ">Ponto<" not in html
        assert ">Times<" not in html

    def test_work_page_nav_shows_management_links_for_admin(self, client, uow):
        # Executivo and Relatórios are secretary-only, both in the desktop menu
        # and in the mobile bottom tray.
        uid = _create_user(uow, "adm_moded@test.com", role="admin")
        _login(client, uid)
        r = client.get("/work/tasks")
        assert r.status_code == 200
        html = r.data.decode("utf-8")
        assert "Executivo" in html
        assert "Relatórios" in html
        assert ">Gestão<" in html
        assert 'title="Executivo"' in html
        assert 'title="Relatórios"' in html
        assert 'title="Wiki"' in html

    def test_clock_page_shows_secretary_shortcuts_for_admin(self, client, uow):
        # Secretaries get a "Secretaria" menu on the clock side so they do not
        # have to type /work/exec or /work/reports manually.
        uid = _create_user(uow, "adm_modeg@test.com", role="admin", complete_profile=True)
        _login(client, uid)
        r = client.get("/")
        assert r.status_code == 200
        html = r.data.decode("utf-8")
        assert ">Secretaria<" in html
        assert 'href="/work/exec"' in html
        assert 'href="/work/reports"' in html
        assert 'title="Executivo"' in html
        assert 'title="Relatórios"' in html

    def test_clock_page_hides_secretary_shortcuts_for_employee(self, client, uow):
        uid = _create_user(uow, "emp_modeh@test.com", role="employee", complete_profile=True, with_schedule=True)
        _login(client, uid)
        html = client.get("/").data.decode("utf-8")
        assert ">Secretaria<" not in html
        assert 'title="Executivo"' not in html
        assert 'title="Relatórios"' not in html

    def test_clock_page_nav_is_isolated(self, client, uow):
        # The clock dashboard renders the clock nav + the Workforce switch entry
        # and must not show workforce-only links (Tarefas/Executivo/Notas).
        uid = _create_user(uow, "emp_modee@test.com", role="employee")
        _login(client, uid)
        r = client.get("/")
        assert r.status_code == 200
        html = r.data.decode("utf-8")
        assert ">Ponto<" in html
        assert ">Dados<" in html
        assert ">Workforce<" in html
        assert "app-mode-switch-track" in html
        assert "app-mode-switch-knob" in html
        assert 'data-mode="clock"' in html
        assert ">Tarefas<" not in html
        assert ">Executivo<" not in html
        assert ">Notas<" not in html

    def test_clock_switch_absent_when_workforce_disabled(self, client, uow, monkeypatch):
        from src.entrypoints import flask_app as app_mod
        monkeypatch.setattr(app_mod, "WORKFORCE_ENABLED", False)
        uid = _create_user(uow, "emp_modef@test.com", role="employee")
        _login(client, uid)
        r = client.get("/")
        assert r.status_code == 200
        html = r.data.decode("utf-8")
        assert "data-app-mode=" in html
        assert ">Workforce<" not in html  # switch not rendered to non-workforce installs
        assert 'id="appModeSwitch"' not in html


# ===================================================================
# WORKFORCE DASHBOARD (new landing)
# ===================================================================

class TestWorkDashboard:
    def test_dashboard_renders_for_employee(self, client, uow):
        uid = _create_user(uow, "emp_dash@test.com", role="employee")
        _login(client, uid)
        r = client.get("/work")
        assert r.status_code == 200
        assert "Painel Workforce".encode("utf-8") in r.data
        assert 'data-app-mode="work"'.encode("utf-8") in r.data

    def test_dashboard_shows_scoped_team(self, client, uow):
        uid = _create_user(uow, "emp_dashb@test.com", role="employee")
        _login(client, uid)
        r = client.get("/work")
        assert r.status_code == 200
        html = r.data.decode("utf-8")
        assert "__route_default__" in html
        assert "Atividade recente" in html

    def test_dashboard_empty_when_no_team(self, client, uow):
        from src.domain.model import User
        from werkzeug.security import generate_password_hash
        with uow:
            user = User(email="emp_dashc@test.com", password_hash=generate_password_hash("pass"), role="employee", team_id=None)
            uow.session.add(user)
            uow.commit()
            uid = user.user_id
        _login(client, uid)
        r = client.get("/work")
        assert r.status_code == 200
        assert "Nenhum time em seu escopo".encode("utf-8") in r.data

    def test_dashboard_kanban_filters_by_objective(self, client, uow):
        emp_id = _create_user(uow, "emp_dashokr@test.com", role="employee")
        with uow:
            team_id = uow.users.get_user_by_id(emp_id).team_id
            from src.service_layer.user_service import register_user
            register_user(uow, "boss_dashokr@test.com", "pass", "gestor")
            boss = uow.users.get_user_by_email("boss_dashokr@test.com")
            boss.team_id = team_id
            uow.commit()
            boss_id = boss.user_id
        with uow:
            from src.service_layer.accomplishment_service import create_accomplishment
            from src.service_layer.task_service import create_task
            objective = create_accomplishment(
                uow, boss_id, team_id=team_id, title="Objetivo filtrado",
                start_date=date(2026, 1, 1),
            )
            objective_id = objective.accomplishment_id
            linked_id = create_task(
                uow, boss_id, team_id=team_id, title="Cartão do objetivo",
                accomplishment_id=objective_id,
            ).task_id
            other_id = create_task(
                uow, boss_id, team_id=team_id, title="Cartão solto",
            ).task_id
        _login(client, emp_id)
        html = client.get(f"/work?objective_id={objective_id}").data.decode("utf-8")
        assert "OKR em foco" in html
        assert f'data-task-id="{linked_id}"' in html
        assert f'data-task-id="{other_id}"' not in html
        assert "Objetivo filtrado" in html


class TestWorkReports:
    def test_reports_redirects_for_employee(self, client, uow):
        uid = _create_user(uow, "emp_wrep@test.com", role="employee")
        _login(client, uid)
        r = client.get("/work/reports", follow_redirects=False)
        assert r.status_code == 302

    def test_reports_renders_for_admin(self, client, uow):
        uid = _create_user(uow, "adm_wrep@test.com", role="admin")
        _login(client, uid)
        r = client.get("/work/reports")
        assert r.status_code == 200
        html = r.data.decode("utf-8")
        assert "Relatórios" in html
        assert 'data-app-mode="work"' in html
        assert "Relatório Workforce" in html

    def test_reports_date_filter_filters_rows(self, client, uow):
        team_id = _default_team(uow)
        boss_id = _create_user(uow, "boss_wrep@test.com", role="admin")
        with uow:
            from src.service_layer.accomplishment_service import create_accomplishment
            create_accomplishment(
                uow, boss_id, team_id=team_id, title="Conquista no período",
                start_date=date(2026, 3, 10), end_date=date(2026, 3, 20),
            )
        _login(client, boss_id)
        r = client.get("/work/reports?from=2026-06-01&to=2026-06-30")
        assert r.status_code == 200
        assert "Conquista no período".encode("utf-8") not in r.data
        r2 = client.get("/work/reports?from=2026-03-01&to=2026-03-31")
        assert "Conquista no período".encode("utf-8") in r2.data

    def test_reports_period_swapped_is_safe(self, client, uow):
        uid = _create_user(uow, "adm_wrepswap@test.com", role="admin")
        _login(client, uid)
        r = client.get("/work/reports?from=2026-06-30&to=2026-06-01")
        assert r.status_code == 200

    def test_reports_out_of_scope_team_redirects(self, client, uow):
        uid = _create_user(uow, "adm_wrepscope@test.com", role="admin")
        _login(client, uid)
        r = client.get("/work/reports?team_id=999999")
        assert r.status_code == 302


class TestWorkGuides:
    @pytest.mark.parametrize("url", [
        "/work",
        "/work/tasks",
        "/work/accomplishments",
        "/work/ideas",
        "/work/teams",
        "/work/5s",
        "/work/culture/wiki",
        "/work/culture/likes",
        "/work/culture/events",
        "/work/exec",
        "/work/reports",
    ])
    def test_every_work_page_has_guide(self, client, uow, url):
        role = "admin" if url in ("/work/exec", "/work/reports") else "employee"
        uid = _create_user(uow, f"emp_guide_{abs(hash(url)) % 10**6}@test.com", role=role)
        _login(client, uid)
        r = client.get(url)
        assert r.status_code == 200
        assert "Como funciona?".encode("utf-8") in r.data


# ===================================================================
