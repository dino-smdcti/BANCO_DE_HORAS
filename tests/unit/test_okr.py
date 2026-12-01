from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.adapters.orm import metadata, start_mappers
from src.domain.model import UserRole
from src.service_layer.accomplishment_service import create_accomplishment
from src.service_layer.okr_service import objective_progress, objective_rollup
from src.service_layer.task_service import (
        add_checklist_item,
        create_task,
        edit_task,
        list_tasks,
        toggle_checklist_item,
        update_task_status,
)
from src.service_layer.team_service import create_team
from src.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from src.service_layer.user_service import register_user


@pytest.fixture
def uow():
        engine = create_engine("sqlite:///:memory:")
        metadata.create_all(engine)
        session_factory = sessionmaker(bind=engine, expire_on_commit=False)
        start_mappers()
        return SqlAlchemyUnitOfWork(session_factory)


def _setup(uow):
        register_user(uow, "boss@test.com", "pass", UserRole.GESTOR.value)
        admin = uow.users.get_user_by_email("boss@test.com").user_id
        create_team(uow, admin, "Time A")
        create_team(uow, admin, "Time B")
        team_a = uow.users.get_team_by_name("Time A").team_id
        team_b = uow.users.get_team_by_name("Time B").team_id
        return admin, team_a, team_b


def _objective(uow, admin, team_id, title, **kwargs):
        with uow:
                return create_accomplishment(
                        uow,
                        admin,
                        team_id=team_id,
                        title=title,
                        start_date=kwargs.get("start_date", date(2026, 1, 1)),
                        end_date=kwargs.get("end_date"),
                        target_date=kwargs.get("target_date"),
                )


def test_task_objective_progress_follows_checklist(uow):
        admin, team_a, _ = _setup(uow)
        objective = _objective(uow, admin, team_a, "Melhorar atendimento")

        with uow:
                task = create_task(
                        uow,
                        admin,
                        team_id=team_a,
                        title="Mapear filas",
                        accomplishment_id=objective.accomplishment_id,
                )
                task_id = task.task_id
                item_a = add_checklist_item(uow, admin, task_id, "Entrevistar equipe").checklist_item_id
                add_checklist_item(uow, admin, task_id, "Documentar processo")

        tasks = list_tasks(uow, admin)
        linked = next(t for t in tasks if t.task_id == task_id)
        assert linked.accomplishment_id == objective.accomplishment_id

        progress = objective_progress(objective, tasks)
        assert progress["uses_tasks"] is True
        assert progress["task_count"] == 1
        assert progress["percent"] == 0

        toggle_checklist_item(uow, admin, task_id, item_a, True)
        progress = objective_progress(objective, list_tasks(uow, admin))
        assert progress["percent"] == 50

        # Completing every item submits the card for approval and reaches 100%.
        tasks = list_tasks(uow, admin)
        remaining = next(
                item for item in next(t for t in tasks if t.task_id == task_id).checklist_items
                if item.checklist_item_id != item_a
        )
        toggle_checklist_item(uow, admin, task_id, remaining.checklist_item_id, True)
        progress = objective_progress(objective, list_tasks(uow, admin))
        assert progress["percent"] == 100
        assert progress["health"] == "achieved"


def test_objective_without_tasks_keeps_status_fallback(uow):
        admin, team_a, _ = _setup(uow)
        open_objective = _objective(uow, admin, team_a, "Em aberto")
        done_objective = _objective(
                uow, admin, team_a, "Concluído", end_date=date(2026, 2, 1)
        )

        tasks = list_tasks(uow, admin)
        assert objective_progress(open_objective, tasks)["percent"] == 0
        assert objective_progress(done_objective, tasks)["percent"] == 100


def test_cancelled_task_is_ignored_in_progress(uow):
        admin, team_a, _ = _setup(uow)
        objective = _objective(uow, admin, team_a, "Com cancelamento")
        with uow:
                keep = create_task(
                        uow, admin, team_id=team_a, title="Ativa",
                        accomplishment_id=objective.accomplishment_id,
                ).task_id
                cancelled = create_task(
                        uow, admin, team_id=team_a, title="Cancelada",
                        accomplishment_id=objective.accomplishment_id,
                ).task_id
                item = add_checklist_item(uow, admin, keep, "Passo").checklist_item_id
                toggle_checklist_item(uow, admin, keep, item, True)
                update_task_status(uow, admin, cancelled, "cancelled")

        progress = objective_progress(objective, list_tasks(uow, admin))
        assert progress["active_task_count"] == 1
        assert progress["completed_task_count"] == 1
        assert progress["percent"] == 100  # the single active card is fully checked


def test_task_objective_must_belong_to_same_team(uow):
        admin, team_a, team_b = _setup(uow)
        objective = _objective(uow, admin, team_b, "Objetivo do time B")
        with pytest.raises(ValueError):
                create_task(
                        uow, admin, team_id=team_a, title="Tarefa",
                        accomplishment_id=objective.accomplishment_id,
                )


def test_edit_task_links_and_clears_objective(uow):
        admin, team_a, _ = _setup(uow)
        objective = _objective(uow, admin, team_a, "Objetivo")
        with uow:
                task_id = create_task(uow, admin, team_id=team_a, title="Tarefa").task_id

        edit_task(uow, admin, task_id, accomplishment_id=objective.accomplishment_id)
        with uow:
                assert uow.users.get_task_by_id(task_id).accomplishment_id == objective.accomplishment_id

        edit_task(uow, admin, task_id, clear_accomplishment=True)
        with uow:
                assert uow.users.get_task_by_id(task_id).accomplishment_id is None


def test_objective_rollup_counts_health(uow):
        admin, team_a, _ = _setup(uow)
        achieved = _objective(uow, admin, team_a, "Atingido", end_date=date(2026, 2, 1))
        late = _objective(uow, admin, team_a, "Atrasado", target_date=date(2020, 1, 1))
        on_track = _objective(uow, admin, team_a, "No prazo", target_date=date(2099, 1, 1))

        rollup = objective_rollup([achieved, late, on_track], [])
        assert rollup["total"] == 3
        assert rollup["achieved"] == 1
        assert rollup["late"] == 1
        assert rollup["on_track"] == 1
