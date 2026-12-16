#  Copyright (C) 2025 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#  #
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#  #
#  You should have received a copy of the GNU Affero General Public License
#  along with this program.  If not, see <https://www.gnu.org/licenses/>.

import time
from starlette.exceptions import HTTPException

from classes.l10n.l10n import _
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.rules.rules_store import rules_triggers_store
from database.session import write_session, read_session
from entities.camera import CameraEntity
from entities.camera_area import CameraAreaEntity
from entities.device import DeviceEntity
from entities.rule_entity import RuleEntity, RuleNode, RuleEdge
from entities.sensor_entity import SensorEntity
from entities.storage import StorageEntity
from models.camera_area_model import CameraAreaBaseModel
from models.pagination_model import PageParams, PaginatedResponse
from models.rule_condition_models import RuleConditionEntitiesParams
from models.rule_model import (
    RuleCreate,
    RuleNodeTypes,
    RuleNodeTypeKeys,
    RuleNodeData, NodePosition,
    RuleGraphUpdate,
    RuleNodeFlow,
    RuleUpdate,
    RuleNodeEl,
    RuleNodeModel,
    RuleModel,
    NodeDataWithList, NodeVisualize
)
from models.sensor_model import SensorModelWithDevice
from models.ui_models import UiListItem, UiListItemParent
from repositories.area_repository import CameraAreaRepository
from repositories.base_repository import BaseRepository
from repositories.camera_repository import CameraRepository
from sqlmodel import select, delete, col

from repositories.device_repository import DeviceRepository
from repositories.sensor_repository import SensorRepository
from repositories.storage_repository import StorageRepository


class RulesRepository(BaseRepository):
    @classmethod
    def get_rules(cls):
        with read_session() as sess:
            try:
                rules = sess.exec(
                    select(RuleEntity)
                ).all()
                return [
                    RuleModel.model_validate(
                        rule.to_dict(
                            include_relationships=True
                        )
                    )
                    for rule in rules
                ]
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)

    @classmethod
    def get_rule(cls, rule_id: int):
        with read_session() as sess:
            try:
                rule = sess.get(RuleEntity, rule_id)
                if not rule:
                    raise HTTPException(status_code=404, detail="Rule not found")
                return RuleModel.model_validate(
                    rule.to_dict(
                        include_relationships=True
                    )
                )
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)

    @classmethod
    def reindex_triggers(cls, session=None) -> None:
        """Перечитывает индекс триггеров только по включённым правилам."""
        def _load(sess):
            orm_triggers: list[RuleNode] = sess.exec(
                select(RuleNode)
                .join(RuleEntity, RuleNode.rule_id == RuleEntity.id)
                .where(
                    RuleNode.type == RuleNodeTypes.TRIGGER.value,
                    RuleEntity.enabled == True,  # noqa: E712
                )
            ).all()
            return [
                NodeVisualize.model_validate(t.to_dict())
                for t in orm_triggers
            ]

        try:
            if session is not None:
                rules_triggers_store.reread(_load(session))
            else:
                with read_session() as sess:
                    rules_triggers_store.reread(_load(sess))
        except Exception as e:
            Logger.err(f"Failed to reindex rule triggers: {e}", LoggerType.APP)

    @classmethod
    def delete_rule(cls, rule_id: int) -> bool:
        deleted = False
        with write_session() as sess:
            try:
                sess.exec(delete(RuleEdge).where(col(RuleEdge.rule_id) == rule_id))
                sess.exec(delete(RuleNode).where(col(RuleNode.rule_id) == rule_id))
                rule = sess.get(RuleEntity, rule_id)
                if not rule:
                    raise HTTPException(status_code=404, detail=_("Rule not found"))
                sess.delete(rule)
                deleted = True
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)
                return False
        if deleted:
            cls.reindex_triggers()
        return deleted

    @classmethod
    def add_rule(cls, rule_data: RuleCreate):
        with write_session() as sess:
            try:
                db_rule = RuleEntity.model_validate(rule_data)
                sess.add(db_rule)
                # Нужен id правила для стартового узла
                sess.flush()
                # Добавляем стартовый узел
                start_node = RuleNode(
                    id=time.time(),
                    type=RuleNodeTypes.START,
                    position=NodePosition(
                        x=50,
                        y=50
                    ).model_dump(),
                    rule_id=db_rule.id,
                    key=RuleNodeTypeKeys.RULE_START,
                    data=RuleNodeData(
                        options={},
                        flow=RuleNodeFlow(
                            el=RuleNodeEl(
                                type=RuleNodeTypes.START
                            )
                        )
                    ).model_dump()
                )
                sess.add(start_node)
                sess.flush()

                return RuleModel.model_validate(
                    db_rule.to_dict(
                        include_relationships=True
                    )
                )
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)

    @classmethod
    def update_rule(cls, rule_id: int, rule_data: RuleUpdate):
        """Обновляет метаданные правила (name/description/enabled/priority)."""
        with write_session() as sess:
            rule = sess.get(RuleEntity, rule_id)
            if not rule:
                raise HTTPException(status_code=404, detail=_("Rule not found"))
            for field in rule_data.model_fields_set:
                setattr(rule, field, getattr(rule_data, field))
            sess.add(rule)
            result = RuleModel.model_validate(
                rule.to_dict(include_relationships=True)
            )
        cls.reindex_triggers()
        return result

    @classmethod
    def update_rule_graph(
            cls,
            rule_id: int,
            graph_data: RuleGraphUpdate
    ):
        with write_session() as session:
            try:
                # Удаляем старые узлы и связи
                session.exec(delete(RuleEdge).where(col(RuleEdge.rule_id) == rule_id))
                session.exec(delete(RuleNode).where(col(RuleNode.rule_id) == rule_id))

                # Добавляем новые узлы
                for node in graph_data.nodes:
                    node_data = NodeDataWithList(**node.data.model_dump())
                    db_node = RuleNode(
                        id=node.id,
                        type=node.type,
                        position=node.position.model_dump(),
                        rule_id=rule_id,
                        data=node_data.model_dump(),
                        key=node_data.flow.el.key,
                    )
                    session.add(db_node)
                session.flush()

                # Добавляем новые связи
                for edge in graph_data.edges:
                    db_edge = RuleEdge(
                        id=edge.id,
                        source=edge.source,
                        target=edge.target,
                        source_handle=edge.source_handle,
                        target_handle=edge.target_handle,
                        rule_id=rule_id
                    )
                    session.add(db_edge)
                rule = session.get(RuleEntity, rule_id)
                result = RuleModel.model_validate(
                    rule.to_dict(
                        include_relationships=True
                    )
                )
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)
                return None
        cls.reindex_triggers()
        return result

    @classmethod
    def get_node(cls, node_id: str):
        with read_session() as sess:
            try:
                node = sess.get(RuleNode, node_id)
                if not node:
                    raise HTTPException(status_code=404, detail="Node not found")
                return RuleNodeModel.model_validate(
                    node.model_dump()
                )
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)

    @staticmethod
    def _empty_paginated(params: PageParams) -> PaginatedResponse:
        return PaginatedResponse(
            items=[],
            total=0,
            page=params.page,
            size=params.size,
            pages=0,
        )

    @classmethod
    def get_node_entities_by_trigger(cls, trigger: str | None, params: PageParams):
        with read_session() as sess:
            try:
                if trigger is None:
                    return cls._empty_paginated(params)
                res = None
                _items = []
                trigger = RuleNodeTypeKeys(trigger)
                if trigger in (
                        RuleNodeTypeKeys.MOTION_START,
                        RuleNodeTypeKeys.MOTION_END
                ):
                    # cameras = CameraRepository.get_cameras()
                    res = CameraAreaRepository.find_paginated(
                        session=sess,
                        page_params=params,
                        search_term=params.term,
                        search_fields=[
                            CameraAreaEntity.name
                        ]
                    )
                    all_areas: list[CameraAreaBaseModel] = res.items
                    for area in all_areas:
                        _items.append(
                            UiListItem(
                                id=area.id,
                                name=area.name,
                                icon='mdi-texture-box',
                                color=area.color
                            )
                        )

                elif trigger in (
                        RuleNodeTypeKeys.DEVICES_CHANGES,
                        RuleNodeTypeKeys.DEVICES_ONLINE,
                        RuleNodeTypeKeys.DEVICES_OFFLINE,
                ):
                    res = DeviceRepository.find_paginated(
                        session=sess,
                        page_params=params,
                        search_term=params.term,
                        search_fields=[
                            DeviceEntity.name,
                            DeviceEntity.description,
                            DeviceEntity.title
                        ]
                    )
                    for device in res.items:
                        _items.append(
                            UiListItem(
                                id=device.id,
                                name=device.name,
                                description=device.title,
                                icon='mdi-chip',
                            )
                        )
                elif trigger in (
                        RuleNodeTypeKeys.CAMERAS_ONLINE,
                        RuleNodeTypeKeys.CAMERAS_OFFLINE,
                ):
                    res = CameraRepository.find_paginated(
                        session=sess,
                        page_params=params,
                        search_term=params.term,
                        search_fields=[
                            CameraEntity.name,
                            CameraEntity.ip
                        ]
                    )
                    for camera in res.items:
                        _items.append(
                            UiListItem(
                                id=camera.id,
                                name=camera.name,
                                description=camera.ip,
                                icon='mdi-video',
                            )
                        )
                elif trigger in (
                        RuleNodeTypeKeys.STORAGES_ONLINE,
                        RuleNodeTypeKeys.STORAGES_OFFLINE,
                ):
                    res = StorageRepository.find_paginated(
                        session=sess,
                        page_params=params,
                        search_term=params.term,
                        search_fields=[
                            StorageEntity.name,
                            StorageEntity.path
                        ]
                    )
                    for storage in res.items:
                        _items.append(
                            UiListItem(
                                id=storage.id,
                                name=storage.name,
                                description=storage.path or storage.type,
                                icon='mdi-harddisk',
                            )
                        )
                elif trigger == RuleNodeTypeKeys.SENSORS_CHANGES:

                    res = SensorRepository.find_paginated(
                        session=sess,
                        page_params=params,
                        search_term=params.term,
                        search_fields=[
                            SensorEntity.name,
                            SensorEntity.visible_name,
                            SensorEntity.identifier
                        ],
                        include_relationships=True
                    )
                    ar: list[SensorModelWithDevice] = res.items
                    for sensor in ar:
                        _items.append(
                            UiListItem(
                                id=sensor.id,
                                name=sensor.identifier,
                                description=sensor.visible_name or sensor.name,
                                icon=sensor.icon or 'mdi-chip',
                                parent=UiListItemParent(
                                    id=sensor.device.id,
                                    name=sensor.device.name,
                                    title=sensor.device.title
                                )
                            )
                        )

                if res is None:
                    return cls._empty_paginated(params)
                return PaginatedResponse(
                    items=_items,
                    total=res.total,
                    page=res.page,
                    size=res.size,
                    pages=res.pages,
                )
            except Exception as e:
                Logger.err(str(e), LoggerType.APP)
                return cls._empty_paginated(params)

    @classmethod
    def get_node_entities_by_node(cls, node_id: str):
        try:
            node = cls.get_node(node_id)
            if node:
                trigger = node.data.flow.el.key
                ids = node.data.options.get("ids")
                res = []
                if ids is not None:
                    with read_session() as sess:
                        try:
                            if trigger in (
                                    RuleNodeTypeKeys.MOTION_START,
                                    RuleNodeTypeKeys.MOTION_END
                            ):
                                areas = sess.exec(
                                    select(CameraAreaEntity).where(
                                        col(CameraAreaEntity.id).in_(ids)
                                    )
                                ).all()
                                for area in areas:
                                    res.append(
                                        UiListItem(
                                            id=area.id,
                                            name=area.name,
                                            icon='mdi-texture-box',
                                            color=area.color
                                        )
                                    )
                            elif trigger == RuleNodeTypeKeys.DEVICES_CHANGES:
                                devices = sess.exec(
                                    select(DeviceEntity).where(
                                        col(DeviceEntity.id).in_(ids)
                                    )
                                ).all()
                                for device in devices:
                                    res.append(
                                        UiListItem(
                                            id=device.id,
                                            name=device.name,
                                            description=device.title,
                                            icon='mdi-chip',
                                        )
                                    )
                        except Exception as e:
                            Logger.err(str(e), LoggerType.APP)

                return [UiListItem.model_validate(item) for item in res]

            raise HTTPException(status_code=404, detail="Node not found")
        except Exception as e:
            Logger.err(str(e), LoggerType.APP)

    @classmethod
    def get_rule_condition_entities(cls, params: RuleConditionEntitiesParams):
        return params
