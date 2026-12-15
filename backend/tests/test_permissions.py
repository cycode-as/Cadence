"""Tests for Role-Based and Scope-Based authorization."""

import pytest

from policy.permissions import AuthorizationError, check_scope, enforce_scope


def test_co_and_ano_unit_scope(seed_data):
    co = seed_data["co"]
    ano = seed_data["ano"]
    unit = seed_data["unit"]

    # Allowed within their unit
    assert check_scope(co, target_unit_id=unit.id) is True
    assert check_scope(ano, target_unit_id=unit.id) is True

    # Denied outside their unit
    assert check_scope(co, target_unit_id="non-existent-unit-id") is False
    assert check_scope(ano, target_unit_id="non-existent-unit-id") is False

    # ANO with contingent_id=None fails closed for contingent/company/squad resources
    unassigned_ano = type(ano)(
        id="ano-unassigned",
        unit_id=unit.id,
        contingent_id=None,
        email="ano.unassigned@cadence.ncc",
        password_hash=ano.password_hash,
        full_name="Unassigned ANO",
        role=ano.role,
        is_active=True,
    )
    assert (
        check_scope(
            unassigned_ano,
            target_unit_id=unit.id,
            target_contingent_id=seed_data["contingent"].id,
        )
        is False
    )
    assert (
        check_scope(
            unassigned_ano,
            target_unit_id=unit.id,
            target_company_id=seed_data["company"].id,
        )
        is False
    )
    assert (
        check_scope(
            unassigned_ano,
            target_unit_id=unit.id,
            target_squad_id=seed_data["squad1"].id,
        )
        is False
    )
    # CO with contingent_id=None retains unit-wide access across contingents
    assert (
        check_scope(
            co,
            target_unit_id=unit.id,
            target_contingent_id=seed_data["contingent"].id,
        )
        is True
    )
    assert (
        check_scope(
            co,
            target_unit_id=unit.id,
            target_squad_id=seed_data["squad1"].id,
        )
        is True
    )

    # Assigned ANO cannot pass squad-only or company-only scope check without target_contingent_id
    assert (
        check_scope(
            ano,
            target_unit_id=unit.id,
            target_squad_id=seed_data["squad1"].id,
        )
        is False
    )
    assert (
        check_scope(
            ano,
            target_unit_id=unit.id,
            target_company_id=seed_data["company"].id,
        )
        is False
    )
    # Assigned ANO passes when matching target_contingent_id is provided
    assert (
        check_scope(
            ano,
            target_unit_id=unit.id,
            target_contingent_id=seed_data["contingent"].id,
            target_squad_id=seed_data["squad1"].id,
        )
        is True
    )


def test_juo_scope(seed_data):
    juo = seed_data["juo"]
    squad1 = seed_data["squad1"]
    squad2 = seed_data["squad2"]

    # JUO assigned to squad1
    assert check_scope(juo, target_unit_id=juo.unit_id, target_squad_id=squad1.id) is True
    assert check_scope(juo, target_unit_id=juo.unit_id, target_squad_id=squad2.id) is False
    assert check_scope(juo, target_unit_id="non-existent-unit-id") is False


def test_leader_squad_scope(seed_data):
    leader = seed_data["leader"]
    squad1 = seed_data["squad1"]
    squad2 = seed_data["squad2"]

    # Leader can only access squad1
    assert check_scope(leader, target_squad_id=squad1.id) is True
    assert check_scope(leader, target_squad_id=squad2.id) is False


def test_cadet_self_scope_only(seed_data):
    cadet1 = seed_data["cadet1"]
    cadet2 = seed_data["cadet2"]
    squad_id = getattr(cadet1.cadet_profile, "squad_id", None) or getattr(cadet1, "squad_id", None)

    # Cadet can only access their own records
    assert check_scope(cadet1, target_cadet_id=cadet1.id) is True
    assert check_scope(cadet1, target_cadet_id=cadet2.id) is False
    assert check_scope(cadet1, target_squad_id=squad_id) is False


def test_enforce_scope_exception(seed_data):
    cadet1 = seed_data["cadet1"]
    cadet2 = seed_data["cadet2"]

    # Passing check raises nothing
    enforce_scope(cadet1, target_cadet_id=cadet1.id)

    # Failing check raises AuthorizationError
    with pytest.raises(AuthorizationError):
        enforce_scope(cadet1, target_cadet_id=cadet2.id)


def test_contract_can_permissions(seed_data):
    from policy.permissions import can

    cadet = seed_data["cadet1"]
    leader = seed_data["leader"]
    juo = seed_data["juo"]
    ano = seed_data["ano"]
    co = seed_data["co"]

    # Cadet
    assert can(cadet, "leave.apply") is True
    assert can(cadet, "attendance.mark") is False
    assert can(cadet, "notice.publish") is False

    # Leader
    assert can(leader, "attendance.mark") is True
    assert can(leader, "leave.forward") is True
    assert can(leader, "attendance.approve") is False

    # JUO
    assert can(juo, "attendance.review") is True
    assert can(juo, "notice.publish") is True
    assert can(juo, "attendance.approve") is False

    # ANO
    assert can(ano, "attendance.approve") is True
    assert can(ano, "leave.decide") is True
    assert can(ano, "roster.manage") is True

    # CO
    assert can(co, "leave.decide") is True
    assert can(co, "attendance.edit_locked") is True


def test_unassigned_juo_and_leader_fail_closed(seed_data):
    """Unassigned JUOs/Leaders fail closed; RoleAssignment and CO/ANO behavior stays intact."""
    from types import SimpleNamespace

    from database.models import Role, ScopeType

    unit = seed_data["unit"]
    contingent = seed_data["contingent"]
    company = seed_data["company"]
    squad1 = seed_data["squad1"]
    squad2 = seed_data["squad2"]
    co = seed_data["co"]
    ano = seed_data["ano"]
    cadet1 = seed_data["cadet1"]

    # 1. Unassigned JUO (no CadetProfile and no active RoleAssignment)
    inactive_ra = SimpleNamespace(
        is_active=False, scope_type=ScopeType.COMPANY, scope_id=company.id
    )
    unassigned_juo = SimpleNamespace(
        id="juo-unassigned",
        unit_id=unit.id,
        contingent_id=contingent.id,
        role=Role.JUO,
        cadet_profile=None,
        role_assignments=[inactive_ra],
    )
    assert (
        check_scope(
            unassigned_juo,
            target_unit_id=unit.id,
            target_contingent_id=contingent.id,
            target_company_id=company.id,
        )
        is False
    )
    assert (
        check_scope(
            unassigned_juo,
            target_unit_id=unit.id,
            target_company_id=company.id,
            target_squad_id=squad1.id,
        )
        is False
    )
    assert check_scope(unassigned_juo, target_cadet_id=cadet1.id) is False
    with pytest.raises(AuthorizationError):
        enforce_scope(unassigned_juo, target_unit_id=unit.id, target_company_id=company.id)

    # 2. Assigned JUO via active RoleAssignment (company-level without CadetProfile)
    active_company_ra = SimpleNamespace(
        is_active=True, scope_type=ScopeType.COMPANY, scope_id=company.id
    )
    assigned_juo = SimpleNamespace(
        id="juo-company-ra",
        unit_id=unit.id,
        contingent_id=contingent.id,
        role=Role.JUO,
        cadet_profile=None,
        role_assignments=[active_company_ra],
    )
    assert (
        check_scope(
            assigned_juo,
            target_unit_id=unit.id,
            target_company_id=company.id,
            target_squad_id=squad1.id,
        )
        is True
    )
    assert (
        check_scope(
            assigned_juo,
            target_unit_id=unit.id,
            target_company_id=company.id,
            target_squad_id=squad2.id,
        )
        is True
    )
    assert (
        check_scope(
            assigned_juo,
            target_unit_id=unit.id,
            target_company_id="other-company-id",
            target_squad_id=squad1.id,
        )
        is False
    )

    # 3. Unassigned Leader (no CadetProfile and no active RoleAssignment)
    unassigned_leader = SimpleNamespace(
        id="leader-unassigned",
        unit_id=unit.id,
        contingent_id=contingent.id,
        role=Role.CADET_LEADER,
        cadet_profile=None,
        role_assignments=[],
    )
    assert (
        check_scope(
            unassigned_leader,
            target_unit_id=unit.id,
            target_company_id=company.id,
            target_squad_id=squad1.id,
        )
        is False
    )
    assert check_scope(unassigned_leader, target_squad_id=squad1.id) is False
    assert check_scope(unassigned_leader, target_company_id=company.id) is False
    with pytest.raises(AuthorizationError):
        enforce_scope(unassigned_leader, target_unit_id=unit.id, target_squad_id=squad1.id)

    # 4. Assigned Leader via active RoleAssignment
    active_squad_ra = SimpleNamespace(
        is_active=True, scope_type=ScopeType.SQUAD, scope_id=squad1.id
    )
    ra_leader = SimpleNamespace(
        id="leader-ra",
        unit_id=unit.id,
        contingent_id=contingent.id,
        role=Role.CADET_LEADER,
        cadet_profile=None,
        role_assignments=[active_squad_ra],
    )
    assert (
        check_scope(
            ra_leader,
            target_unit_id=unit.id,
            target_company_id=company.id,
            target_squad_id=squad1.id,
        )
        is True
    )
    assert (
        check_scope(
            ra_leader,
            target_unit_id=unit.id,
            target_company_id=company.id,
            target_squad_id=squad2.id,
        )
        is False
    )

    # 5. CO & ANO preserved
    assert (
        check_scope(
            co,
            target_unit_id=unit.id,
            target_contingent_id=contingent.id,
            target_squad_id=squad2.id,
        )
        is True
    )
    assert (
        check_scope(
            ano,
            target_unit_id=unit.id,
            target_contingent_id=contingent.id,
            target_company_id=company.id,
            target_squad_id=squad2.id,
        )
        is True
    )
    assert (
        check_scope(
            ano,
            target_unit_id=unit.id,
            target_contingent_id="other-contingent-id",
            target_squad_id=squad1.id,
        )
        is False
    )
