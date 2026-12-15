# Copyright (C) 2026 Mikhail Sazanov
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published
# by the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

from datetime import datetime, timedelta
from typing import Optional

from sqlmodel import delete, select, col

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.rules.rule_context import RuleContext
from database.session import read_session, write_session
from entities.rule_execution import RuleExecutionEntity
from models.rule_execution_model import RuleExecutionModel


class RuleExecutionRepository:
    @staticmethod
    def _to_model(row: RuleExecutionEntity) -> RuleExecutionModel:
        return RuleExecutionModel.model_validate(row.to_dict())

    @classmethod
    def start_context(cls, context: RuleContext) -> Optional[RuleExecutionModel]:
        if context.rule_id is None:
            return None
        try:
            with write_session(expire_on_commit=False) as sess:
                row = RuleExecutionEntity(
                    execution_id=context.execution_id,
                    rule_id=context.rule_id,
                    trigger_key=context.trigger_key,
                    entity_type=context.trigger_entity_type,
                    entity_id=context.trigger_entity_id,
                    status='running',
                    dry_run=context.dry_run,
                    started_at=context.started_at,
                    variables=context.variables or None,
                )
                sess.add(row)
                sess.flush()
                return cls._to_model(row)
        except Exception as e:
            Logger.err(f"Failed to start rule execution log: {e}", LoggerType.RULES)
            return None

    @classmethod
    def finish_context(cls, context: RuleContext, error: Optional[str] = None) -> Optional[RuleExecutionModel]:
        if context.rule_id is None:
            return None
        finished_at = context.finished_at or datetime.now()
        outcomes = [item.model_dump(mode='json') for item in context.outcomes]
        artifacts = context.artifacts_payload()
        has_failed_action = any(not item.ok for item in context.outcomes)
        status = 'failed' if error or has_failed_action else 'success'
        duration_ms = max(0, int((finished_at - context.started_at).total_seconds() * 1000))
        error_text = str(error)[:4000] if error else None
        try:
            with write_session(expire_on_commit=False) as sess:
                row = sess.exec(
                    select(RuleExecutionEntity).where(
                        RuleExecutionEntity.execution_id == context.execution_id
                    )
                ).first()
                if row is None:
                    row = RuleExecutionEntity(
                        execution_id=context.execution_id,
                        rule_id=context.rule_id,
                        trigger_key=context.trigger_key,
                        entity_type=context.trigger_entity_type,
                        entity_id=context.trigger_entity_id,
                        dry_run=context.dry_run,
                        started_at=context.started_at,
                        variables=context.variables or None,
                    )
                row.status = status
                row.finished_at = finished_at
                row.duration_ms = duration_ms
                row.error = error_text
                row.outcomes = outcomes
                row.artifacts = artifacts
                row.variables = context.variables or None
                sess.add(row)
                sess.flush()
                return cls._to_model(row)
        except Exception as e:
            Logger.err(f"Failed to finish rule execution log: {e}", LoggerType.RULES)
            return None

    @classmethod
    def list_by_rule(
            cls,
            rule_id: int,
            limit: int = 50,
            offset: int = 0,
            status: Optional[str] = None,
            dry_run: Optional[bool] = None,
    ) -> list[RuleExecutionModel]:
        with read_session() as sess:
            try:
                statement = select(RuleExecutionEntity).where(
                    RuleExecutionEntity.rule_id == rule_id
                )
                if status:
                    statement = statement.where(RuleExecutionEntity.status == status)
                if dry_run is not None:
                    statement = statement.where(RuleExecutionEntity.dry_run == dry_run)
                statement = statement.order_by(
                    col(RuleExecutionEntity.started_at).desc(),
                    col(RuleExecutionEntity.id).desc(),
                ).offset(offset).limit(limit)
                rows = sess.exec(statement).all()
                return [cls._to_model(row) for row in rows]
            except Exception as e:
                Logger.err(f"Failed to load rule executions: {e}", LoggerType.RULES)
                return []

    @classmethod
    def cleanup_old(cls, days: int = 30) -> int:
        cutoff = datetime.now() - timedelta(days=days)
        try:
            with write_session() as sess:
                result = sess.exec(
                    delete(RuleExecutionEntity).where(
                        col(RuleExecutionEntity.started_at) < cutoff
                    )
                )
                return result.rowcount or 0
        except Exception as e:
            Logger.err(f"Failed to cleanup rule executions: {e}", LoggerType.RULES)
            return 0
