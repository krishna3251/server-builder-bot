"""Builder Planner — Converts server schemas and wizard configurations into structured BuildPlans."""

from __future__ import annotations

import logging
import copy
from typing import Any

import discord

from core.errors import ValidationError
from services.layout_sync import Approval, project
from core.models import Action, ActionType, BuildPlan
from core.risk import assess_plan_risk
from engines.builder.schema import schema_validator

log = logging.getLogger("engines.builder.planner")


class BuilderPlanner:
    """Generates execution plans from server schemas and module selections."""

    def create_plan_from_schema(
        self,
        guild: discord.Guild,
        requester: discord.User | discord.Member,
        schema: dict[str, Any],
        *,
        operation_name: str = "server_build",
        selected_modules: list[str] | None = None,
        skip_existing_roles: bool = True,
        state=None,
    ) -> BuildPlan:
        validated_schema = schema_validator.parse_and_validate(schema)
        warnings = schema_validator.check_security(validated_schema)

        plan = BuildPlan(
            guild_id=guild.id,
            requester_id=requester.id,
            operation=operation_name,
            warnings=warnings,
            metadata={"schema": validated_schema, "selected_modules": selected_modules or []},
        )

        state = state or {}
        try:
            delta = project(guild, validated_schema, state, manager=True)
        except ValueError as error:
            raise ValidationError(str(error)) from error
        plan.approval = Approval.capture(guild, validated_schema, state, requester.id, timeout=180)
        plan.warnings.append(f"Keeping {delta.kept} matching resources. Existing roles are never assigned.")
        if validated_schema.get("auto_assign"):
            plan.warnings.append("Manager does not perform mass assignment.")
        for role_data in delta.schema["roles"]:
            r_name = role_data["name"]
            plan.actions.append(
                Action(
                    type=ActionType.CREATE_ROLE,
                    target=r_name,
                    parameters=role_data,
                )
            )

        # 3. Categories and channels
        for cat_data in delta.schema["categories"]:
            cat_name = cat_data.get("name", "")
            cat_action_id = f"cat_{cat_name}"
            existing = delta.categories.get(cat_name)
            if existing is None:
                plan.actions.append(
                    Action(
                        type=ActionType.CREATE_CATEGORY,
                        target=cat_name,
                        parameters=cat_data,
                        action_id=cat_action_id,
                    )
                )

            for ch_data in cat_data.get("channels", []):
                ch_name = ch_data.get("name", "")
                ch_params = dict(ch_data)
                if existing is None:
                    ch_params["category_target"] = cat_name
                else:
                    ch_params["category_id"] = existing.id
                plan.actions.append(
                    Action(
                        type=ActionType.CREATE_CHANNEL,
                        target=ch_name,
                        parameters=ch_params,
                        dependencies=[] if existing is not None else [cat_action_id],
                    )
                )

        # Rename last so failed resource creation cannot leave a changed guild name.
        server_name = validated_schema.get("server_name")
        if server_name and server_name.strip() != guild.name:
            plan.actions.append(Action(
                type=ActionType.RENAME_GUILD,
                target=server_name.strip(),
                parameters={"name": server_name.strip()},
            ))

        plan.risk_level = assess_plan_risk(plan)
        plan.approved_actions = copy.deepcopy([action.to_dict() for action in plan.actions])
        return plan


builder_planner = BuilderPlanner()
