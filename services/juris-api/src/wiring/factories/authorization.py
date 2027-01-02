"""
Runtime authorization composition.

Creates the complete authorization subsystem.

No authorization business logic belongs in this module.
"""

from __future__ import annotations

from adapters.persistence.sqlalchemy.session import session_factory
from application.authorization.capability.analyzer import DefaultCapabilityAnalyzer
from application.authorization.rbac.execute_gate import RBACExecuteGate
from application.authorization.service import AuthorizationService
from wiring.factories.access_policy import create_rbac


def create_authorization() -> AuthorizationService:
    """
    Create the application authorization service.
    """

    capability_analyzer = DefaultCapabilityAnalyzer()
    rbac = create_rbac()

    execute_gate = RBACExecuteGate(
        rbac=rbac,
    )

    return AuthorizationService(
        capability_analyzer=capability_analyzer,
        rbac=rbac,
        execute_gate=execute_gate,
        session_factory=session_factory,
    )
