# Copyright (C) 2025 Mikhail Sazanov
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

from typing import Any

from classes.rules.rule_context import RuleContext, ActionOutcome
from models.rule_model import NodeVisualize, NodeTriggerOptions, NodeActionOptions
from models.ui_models import UiListItem


class RuleBaseExecutor:
    node: NodeVisualize
    context: RuleContext
    ids: list[int]
    items: list[UiListItem]
    key: str | None

    def __init__(self, node: NodeVisualize, context: RuleContext | None = None):
        self.node = node
        self.context = context or RuleContext()
        self.ids = []
        self.items = []
        self.key = None
        try:
            flow_el = node.data.flow.el if node.data and node.data.flow else None
            self.key = flow_el.key if flow_el and flow_el.key else getattr(node, 'key', None)
        except Exception:
            self.key = getattr(node, 'key', None)

        options = node.data.options if node.data else None
        if isinstance(options, NodeTriggerOptions):
            self.ids = options.ids or []
            self.items = options.items or []

    def action_data(self) -> dict[str, Any]:
        options = self.node.data.options if self.node.data else None
        if isinstance(options, NodeActionOptions):
            return dict(options.action or {})
        return {}

    @staticmethod
    def ok(data: Any = None, message: str | None = None) -> ActionOutcome:
        return ActionOutcome(ok=True, message=message, data=data)

    @staticmethod
    def fail(message: str, data: Any = None) -> ActionOutcome:
        return ActionOutcome(ok=False, message=message, data=data)
