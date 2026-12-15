#  Copyright (C) 2025 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#  #  This program is distributed in the hope that it will be useful,
#  #  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  #  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  #  GNU Affero General Public License for more details.
#  #  You should have received a copy of the GNU Affero General Public License
#  #  along with this program.  If not, see <https://www.gnu.org/licenses/>.
from datetime import datetime
from enum import Enum

from classes.events.event_bus import event_bus
from classes.events.event_types import EventType
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.rules.rule_action_executor import RuleActionExecutor
from classes.rules.rule_condition_executor import RuleConditionExecutor
from classes.rules.rule_context import RuleContext
from classes.rules.rules_store import rules_triggers_store
from models.rule_model import RuleModel, NodeVisualize, EdgeStyle


class ExecutionStatus(str, Enum):
    PENDING = "pending"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"


class RuleExecutor:
    def __init__(
            self,
            rule: RuleModel,
            context: RuleContext | None = None,
            test: bool = False,
            dry_run: bool = False,
    ):
        self.rule: RuleModel = rule
        self.test = test
        self.dry_run = dry_run
        self.nodes = []
        self.edges = []
        self.res = None
        self.start_node = None
        self.context = context or RuleContext(
            rule_id=rule.id,
            rule_name=rule.name,
            dry_run=dry_run,
        )
        if dry_run:
            self.context.dry_run = True

    def set_trigger_id(self, trigger_id: int):
        self.context.trigger_entity_id = trigger_id
        return self

    def execute(self, trigger_id: int | None = None, **kwargs) -> RuleContext:
        if trigger_id is not None and self.context.trigger_entity_id is None:
            self.context.trigger_entity_id = trigger_id
        self.nodes = self.rule.nodes
        self.edges = self.rule.edges
        self.start_node = self.find_start_node()
        if self.start_node is not None:
            self.res = self.parse_recursive(self.start_node, {self.start_node.id})
        self.context.finished_at = datetime.now()

        event_bus.publish(
            EventType.RULE_EXECUTED,
            rule_id=self.rule.id,
            nodes=self.nodes,
            edges=self.edges,
        )
        return self.context

    def find_node_by_id(self, id: str):
        n = [(index, node) for index, node in enumerate(self.nodes) if node.id == id]
        return n[0] if n else None

    def find_start_node(self):
        for node in self.nodes:
            if node.type == 'start':
                return node
        return None

    @staticmethod
    def _condition_branch(handle: str | None) -> str | None:
        if handle is None:
            return None
        if handle in ('output-true', 'output-true-bottom'):
            return 'true'
        if handle in ('output-false', 'output-false-bottom'):
            return 'false'
        return None

    def parse_recursive(self, node: NodeVisualize, path: set[str]):
        node.children = []
        res_data = node
        result: bool = False

        if node.type == 'condition':
            result = self.execute_condition(node)
            Logger.debug(f"Condition node {node.id} result: {result}", LoggerType.RULES)
        elif node.type == 'trigger':
            result = self.execute_trigger(node)
            if not result:
                Logger.debug(f"Trigger {node.id} failed, stopping execution", LoggerType.RULES)
                return res_data
        elif node.type == 'action':
            self.execute_action(node)

        _edges = [(i, e) for i, e in enumerate(self.edges) if e.source == node.id]

        for edge_id, edge_data in _edges:
            should_process = False

            if node.type == 'condition':
                branch = self._condition_branch(edge_data.source_handle)
                if branch == 'true' and result:
                    should_process = True
                    self.edges[edge_id].animated = True
                    self.edges[edge_id].style = EdgeStyle(stroke="green", strokeWidth=3)
                elif branch == 'false' and not result:
                    should_process = True
                    self.edges[edge_id].animated = True
                    self.edges[edge_id].style = EdgeStyle(stroke="red", strokeWidth=3)
            elif node.type == 'trigger':
                should_process = result
                if result:
                    self.edges[edge_id].animated = True
                    self.edges[edge_id].style = EdgeStyle(stroke="purple", strokeWidth=3)
            else:
                should_process = True

            if not should_process:
                continue

            found = self.find_node_by_id(edge_data.target)
            if not found:
                Logger.debug(f'Cannot find next node for edge: {edge_data.id}', LoggerType.RULES)
                continue
            _, next_node = found
            if next_node.id in path:
                Logger.warn(f"Cycle detected in rule {self.rule.id} at node {next_node.id}", LoggerType.RULES)
                continue

            child = self.parse_recursive(next_node, path | {node.id})
            child.source = edge_data.source_handle
            res_data.children.append(child)

        return res_data

    def execute_condition(self, node: NodeVisualize):
        return RuleConditionExecutor(node, context=self.context).execute()

    def execute_trigger(self, node: NodeVisualize):
        if self.test:
            return True

        node_key = node.key or node.data.flow.el.key
        if self.context.trigger_key and node_key != self.context.trigger_key:
            return False
        return rules_triggers_store.find(node_key).exists(self.context.trigger_entity_id)

    def execute_action(self, node: NodeVisualize):
        return RuleActionExecutor(node=node, context=self.context).execute()
