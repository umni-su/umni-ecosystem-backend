import importlib
import inspect
import os
from typing import Optional, Type

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.rules.rule_base_executor import RuleBaseExecutor
from classes.rules.rule_context import ActionOutcome, RuleContext
from models.rule_model import NodeVisualize


class ActionExecutorFactory:
    """Фабрика для динамического создания исполнителей действий из папки actions"""

    # Кэш найденных классов
    _executor_classes_cache = {}

    @classmethod
    def _key_to_class_name(cls, action_key: str) -> str:
        """Преобразование ключа действия в имя класса"""
        parts = action_key.split('.')
        return ''.join(part.capitalize() for part in parts) + 'Executor'

    @classmethod
    def _class_name_to_key(cls, name: str) -> str:
        key_parts = []
        current_part = []
        for char in name[:-8]:  # Убираем 'Executor'
            if char.isupper() and current_part:
                key_parts.append(''.join(current_part).lower())
                current_part = [char]
            else:
                current_part.append(char)
        if current_part:
            key_parts.append(''.join(current_part).lower())
        return '.'.join(key_parts)

    @classmethod
    def _scan_actions_directory(cls) -> dict:
        """Сканирование папки actions и загрузка классов исполнителей"""
        classes_cache = {}
        actions_dir = os.path.join(os.path.dirname(__file__), 'actions')

        if not os.path.exists(actions_dir):
            Logger.warn(f"Actions directory not found: {actions_dir}", LoggerType.RULES)
            return classes_cache

        for file_name in os.listdir(actions_dir):
            if file_name.endswith('.py') and not file_name.startswith('_'):
                module_name = file_name[:-3]

                try:
                    module = importlib.import_module(f'classes.rules.actions.{module_name}')

                    for name, obj in inspect.getmembers(module, inspect.isclass):
                        if (issubclass(obj, RuleBaseExecutor) and
                                obj != RuleBaseExecutor and
                                name.endswith('Executor')):

                            # Класс может явно объявить свой ключ, иначе выводим из имени
                            action_key = getattr(obj, 'action_key', None) or cls._class_name_to_key(name)
                            classes_cache[action_key] = obj
                            Logger.debug(f"Found executor: {action_key} -> {name}", LoggerType.RULES)

                except ImportError as e:
                    Logger.warn(f"Failed to import module {module_name}: {e}", LoggerType.RULES)

        return classes_cache

    @classmethod
    def _get_executor_class(cls, action_key: str) -> Optional[Type[RuleBaseExecutor]]:
        if not cls._executor_classes_cache:
            cls._executor_classes_cache = cls._scan_actions_directory()

        return cls._executor_classes_cache.get(action_key)

    @classmethod
    def execute_action(
            cls,
            node: NodeVisualize,
            context: RuleContext | None = None
    ) -> ActionOutcome:
        """Выполнение действия на основе узла"""
        action_key = node.key or node.data.flow.el.key

        if context is None:
            context = RuleContext(rule_id=node.rule_id)

        if context.dry_run:
            outcome = ActionOutcome(
                node_id=node.id,
                action_key=action_key,
                ok=True,
                skipped=True,
                message='dry_run',
            )
            context.add_outcome(outcome)
            Logger.info(f"Dry-run action skipped: {action_key}", LoggerType.RULES)
            return outcome

        executor_class = cls._get_executor_class(action_key)

        if executor_class is None:
            outcome = ActionOutcome(
                node_id=node.id,
                action_key=action_key,
                ok=False,
                message=f"No executor class found for action: {action_key}",
            )
            context.add_outcome(outcome)
            Logger.err(outcome.message, LoggerType.RULES)
            return outcome

        try:
            Logger.info(f"Executing action: {action_key}", LoggerType.RULES)
            executor = executor_class(node=node, context=context)
            result = executor.execute()
            if isinstance(result, ActionOutcome):
                outcome = result
            elif result is None:
                outcome = ActionOutcome(ok=True)
            elif isinstance(result, bool):
                outcome = ActionOutcome(ok=result)
            else:
                outcome = ActionOutcome(ok=True, data=result)
            outcome.node_id = outcome.node_id or node.id
            outcome.action_key = outcome.action_key or action_key
            context.add_outcome(outcome)
            return outcome
        except Exception as e:
            outcome = ActionOutcome(
                node_id=node.id,
                action_key=action_key,
                ok=False,
                message=str(e),
            )
            context.add_outcome(outcome)
            Logger.err(f"Error executing action '{action_key}': {e}", LoggerType.RULES)
            return outcome

    @classmethod
    def is_action_supported(cls, action_key: str) -> bool:
        return cls._get_executor_class(action_key) is not None

    @classmethod
    def get_available_actions(cls) -> list:
        if not cls._executor_classes_cache:
            cls._executor_classes_cache = cls._scan_actions_directory()
        return list(cls._executor_classes_cache.keys())
