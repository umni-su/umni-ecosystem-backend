#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#  You should have received a copy of the GNU Affero General Public License
#  along with this program.  If not, see <https://www.gnu.org/licenses/>.

from typing import Optional

from sqlalchemy.orm import selectinload
from sqlmodel import col, select

from database.session import read_session, write_session
from entities.dashboard import DashboardEntity
from entities.dashboard_widget import DashboardWidgetEntity
from models.dashboard_model import (
    DashboardCreateModel,
    DashboardLayoutItemModel,
    DashboardModel,
    DashboardUpdateModel,
    DashboardWidgetModel,
    DashboardWidgetUpdateModel,
)


class DashboardRepository:
    @classmethod
    def _to_model(cls, dashboard: DashboardEntity) -> DashboardModel:
        return DashboardModel.model_validate(dashboard.to_dict(include_relationships=True))

    @classmethod
    def _widget_to_model(cls, widget: DashboardWidgetEntity) -> DashboardWidgetModel:
        return DashboardWidgetModel.model_validate(widget.to_dict())

    @classmethod
    def _load(cls, sess, dashboard_id: int) -> DashboardEntity | None:
        return sess.exec(
            select(DashboardEntity)
            .where(col(DashboardEntity.id) == dashboard_id)
            .options(selectinload(DashboardEntity.widgets))
        ).first()

    @classmethod
    def get_dashboards(cls) -> list[DashboardModel]:
        with read_session() as sess:
            rows = sess.exec(
                select(DashboardEntity)
                .options(selectinload(DashboardEntity.widgets))
                .order_by(col(DashboardEntity.is_default).desc(), col(DashboardEntity.id).asc())
            ).all()
            return [cls._to_model(row) for row in rows]

    @classmethod
    def get_dashboard(cls, dashboard_id: int) -> DashboardModel | None:
        with read_session() as sess:
            entity = cls._load(sess, dashboard_id)
            return cls._to_model(entity) if entity else None

    @classmethod
    def get_default_dashboard(cls) -> DashboardModel | None:
        with read_session() as sess:
            entity = sess.exec(
                select(DashboardEntity)
                .where(col(DashboardEntity.is_default) == True)
                .options(selectinload(DashboardEntity.widgets))
            ).first()
            if entity is None:
                entity = sess.exec(
                    select(DashboardEntity)
                    .where(col(DashboardEntity.active) == True)
                    .options(selectinload(DashboardEntity.widgets))
                    .order_by(col(DashboardEntity.id).asc())
                ).first()
            return cls._to_model(entity) if entity else None

    @classmethod
    def _clear_default(cls, sess, exclude_id: int | None = None) -> None:
        rows = sess.exec(
            select(DashboardEntity).where(col(DashboardEntity.is_default) == True)
        ).all()
        for row in rows:
            if exclude_id is None or row.id != exclude_id:
                row.is_default = False
                sess.add(row)

    @classmethod
    def create_dashboard(cls, model: DashboardCreateModel) -> Optional[DashboardModel]:
        with write_session(expire_on_commit=False) as sess:
            exists = sess.exec(
                select(DashboardEntity).where(col(DashboardEntity.slug) == model.slug)
            ).first()
            if exists is not None:
                raise ValueError(f"Dashboard with slug '{model.slug}' already exists")
            if model.is_default:
                cls._clear_default(sess)
            entity = DashboardEntity(
                name=model.name,
                slug=model.slug,
                description=model.description,
                is_default=model.is_default,
                active=model.active,
                options=model.options,
            )
            sess.add(entity)
            sess.flush()
            entity_id = entity.id
            sess.commit()
            sess.expire_all()
            loaded = cls._load(sess, entity_id)
            return cls._to_model(loaded) if loaded else None

    @classmethod
    def update_dashboard(
            cls,
            dashboard_id: int,
            model: DashboardUpdateModel,
    ) -> Optional[DashboardModel]:
        with write_session(expire_on_commit=False) as sess:
            entity = sess.get(DashboardEntity, dashboard_id)
            if entity is None:
                return None
            duplicate = sess.exec(
                select(DashboardEntity)
                .where(col(DashboardEntity.slug) == model.slug)
                .where(col(DashboardEntity.id) != dashboard_id)
            ).first()
            if duplicate is not None:
                raise ValueError(f"Dashboard with slug '{model.slug}' already exists")
            if model.is_default:
                cls._clear_default(sess, exclude_id=dashboard_id)
            entity.name = model.name
            entity.slug = model.slug
            entity.description = model.description
            entity.is_default = model.is_default
            entity.active = model.active
            entity.options = model.options
            sess.add(entity)
            sess.commit()
            sess.expire_all()
            loaded = cls._load(sess, dashboard_id)
            return cls._to_model(loaded) if loaded else None

    @classmethod
    def delete_dashboard(cls, dashboard_id: int) -> bool:
        with write_session() as sess:
            entity = sess.get(DashboardEntity, dashboard_id)
            if entity is None:
                return False
            sess.delete(entity)
            sess.commit()
            return True

    @classmethod
    def create_widget(
            cls,
            dashboard_id: int,
            widget_type: str,
            title: str | None,
            options: dict,
            x: int,
            y: int,
            w: int,
            h: int,
            visible: bool = True,
            sort_order: int | None = None,
    ) -> Optional[DashboardModel]:
        with write_session(expire_on_commit=False) as sess:
            dashboard = cls._load(sess, dashboard_id)
            if dashboard is None:
                return None
            if sort_order is None:
                sort_order = (max((item.sort_order for item in dashboard.widgets), default=-1) + 1)
            widget = DashboardWidgetEntity(
                dashboard_id=dashboard_id,
                type=widget_type,
                title=title,
                options=options,
                x=x,
                y=y,
                w=w,
                h=h,
                visible=visible,
                sort_order=sort_order,
            )
            sess.add(widget)
            sess.commit()
            sess.expire_all()
            loaded = cls._load(sess, dashboard_id)
            return cls._to_model(loaded) if loaded else None

    @classmethod
    def update_widget(
            cls,
            dashboard_id: int,
            widget_id: int,
            model: DashboardWidgetUpdateModel,
    ) -> Optional[DashboardModel]:
        with write_session(expire_on_commit=False) as sess:
            dashboard = cls._load(sess, dashboard_id)
            if dashboard is None:
                return None
            widget = next((item for item in dashboard.widgets if item.id == widget_id), None)
            if widget is None:
                return None
            fields = model.model_fields_set
            if 'type' in fields and model.type:
                widget.type = model.type
            if 'title' in fields:
                widget.title = model.title
            if 'options' in fields:
                widget.options = model.options
            for name in ('x', 'y', 'w', 'h', 'visible', 'sort_order'):
                if name in fields:
                    value = getattr(model, name)
                    if value is not None:
                        setattr(widget, name, value)
            sess.add(widget)
            sess.commit()
            sess.expire_all()
            loaded = cls._load(sess, dashboard_id)
            return cls._to_model(loaded) if loaded else None

    @classmethod
    def delete_widget(cls, dashboard_id: int, widget_id: int) -> Optional[DashboardModel]:
        with write_session(expire_on_commit=False) as sess:
            dashboard = cls._load(sess, dashboard_id)
            if dashboard is None:
                return None
            widget = next((item for item in dashboard.widgets if item.id == widget_id), None)
            if widget is None:
                return None
            sess.delete(widget)
            sess.commit()
            sess.expire_all()
            loaded = cls._load(sess, dashboard_id)
            return cls._to_model(loaded) if loaded else None

    @classmethod
    def save_layout(
            cls,
            dashboard_id: int,
            items: list[DashboardLayoutItemModel],
    ) -> Optional[DashboardModel]:
        with write_session(expire_on_commit=False) as sess:
            dashboard = cls._load(sess, dashboard_id)
            if dashboard is None:
                return None
            by_id = {widget.id: widget for widget in dashboard.widgets}
            ids = [item.id for item in items]
            if len(set(ids)) != len(ids) or any(item_id not in by_id for item_id in ids):
                raise ValueError('Layout contains unknown widget ids')
            for item in items:
                if item.x + item.w > 12:
                    raise ValueError(f"Widget {item.id} is outside the 12-column grid")
                widget = by_id[item.id]
                widget.x = item.x
                widget.y = item.y
                widget.w = item.w
                widget.h = item.h
                widget.visible = item.visible
                widget.sort_order = item.sort_order
                sess.add(widget)
            sess.commit()
            sess.expire_all()
            loaded = cls._load(sess, dashboard_id)
            return cls._to_model(loaded) if loaded else None
