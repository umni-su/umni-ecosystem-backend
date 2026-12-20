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

import cv2
import numpy as np
from datetime import datetime
from typing import List, Optional, Dict, Callable

from classes.logger.logger_types import LoggerType
from database.session import write_session
from entities.camera_area import CameraAreaEntity
from classes.logger.logger import Logger
from sqlmodel import col, select
from models.camera_area_model import CameraAreaBaseModel
from models.camera_model import CameraModelWithRelations
from services.cameras.enums.roi_enum import ROIEventType
from services.cameras.models.roi_models import ROIEvent, ROIDetectionEvent, ROIRecordEvent, ROI
from services.cameras.models.roi_settings import ROISettings


class ROITracker:
    """
    Трекер областей интереса с детекцией движения

    Args:
        rois (List[ROI]): Список областей интереса

    Features:
        - Детекция движения в ROI
        - Защита от ложных срабатываний
        - Логирование событий
        - Визуализация
    """

    def __init__(self, camera: "CameraModelWithRelations"):
        self.resized_frame = None
        self.original_frame = None
        self.rois = []
        self.camera = camera

        # self.rois = [ROI.model_validate(item.model_dump()) for item in self.camera.areas] or []
        self._prev_gray: Optional[np.ndarray] = None
        self._last_valid_gray: Optional[np.ndarray] = None
        self._mask_cache: Dict[tuple[int, int, int], np.ndarray] = {}

        # Состояние системы
        self.recording = False
        self.triggered = False
        self.recording_start_time: Optional[datetime] = None
        self.last_movement_time: Dict[int, Optional[datetime]] = {}
        self.active_movements: set[int] = set()

        # Параметры обработки
        self.threshold = 25
        self.blur_size = 3
        self.morph_size = 2
        self.recording_extension = max(0, int(getattr(camera, 'post_roll_seconds', 5) or 0))
        self._kernel = np.ones((max(1, self.morph_size), max(1, self.morph_size)), np.uint8)

        # Защита от ложных срабатываний
        self.frame_validity_threshold = 20
        self.consecutive_black_frames = 0
        self.max_black_frames = 5
        self.global_diff_threshold = 50
        self.min_solidity = 0.85

        self.frame_diff: Optional[np.ndarray] = None  # Добавляем для хранения diff между кадрам

        self._pending_movements: Dict[int, int] = {}  # Для отслеживания неподтвержденных движений
        self.movement_confirmation_frames = 2  # Количество кадров для подтверждения
        self.min_stable_movement_time = 0.5  # Минимальное время устойчивого движения (сек)

        # Callback функции
        self.on_motion_start: Optional[Callable[[ROIEvent], None]] = None
        self.on_motion_end: Optional[Callable[[ROIEvent], None]] = None
        self.on_recording_start: Optional[Callable[[ROIEvent], None]] = None
        self.on_recording_end: Optional[Callable[[ROIEvent], None]] = None

        self.update_all_rois(self.camera.areas or [])

    def set_callbacks(
            self,
            motion_start: Optional[Callable[[ROIDetectionEvent], None]] = None,
            motion_end: Optional[Callable[[ROIDetectionEvent], None]] = None,
            recording_start: Optional[Callable[[ROIRecordEvent], None]] = None,
            recording_end: Optional[Callable[[ROIRecordEvent], None]] = None
    ):
        """Установка callback-функций"""
        self.on_motion_start = motion_start
        self.on_motion_end = motion_end
        self.on_recording_start = recording_start
        self.on_recording_end = recording_end

    def _trigger_motion_start(self, roi_event: ROIDetectionEvent) -> None:
        """Вызывается при начале движения в ROI"""
        if self.on_motion_start:
            try:
                self.on_motion_start(roi_event)
            except Exception as e:
                Logger.err(f"Ошибка в callback on_motion_start: {e}", LoggerType.CAMERAS)

    def _trigger_motion_end(self, roi_event: ROIDetectionEvent) -> None:
        """Вызывается при окончании движения в ROI"""
        if self.on_motion_end:
            try:
                self.on_motion_end(roi_event)
            except Exception as e:
                Logger.err(f"Ошибка в callback on_motion_end: {e}")

    def _trigger_recording_start(self, roi_event: ROIRecordEvent) -> None:
        """Вызывается при начале записи"""
        if self.on_recording_start:
            try:
                self.on_recording_start(roi_event)
            except Exception as e:
                Logger.err(f"Ошибка в callback on_recording_start: {e}", LoggerType.CAMERAS)

    def _trigger_recording_end(self, roi_event: ROIRecordEvent) -> None:
        """Вызывается при окончании записи"""
        if self.on_recording_end:
            try:
                self.on_recording_end(roi_event)
            except Exception as e:
                Logger.err(f"Ошибка в callback on_recording_end: {e}", LoggerType.CAMERAS)

    def reset_states(self):
        """Сброс всех состояний трекера"""
        self.active_movements.clear()
        self._pending_movements.clear()

    def reset_frame_state(self):
        """Сбрасывает историю кадров (например, после переподключения RTSP)."""
        self._prev_gray = None
        self._last_valid_gray = None
        self.frame_diff = None

    def update_post_roll(self, seconds: int) -> None:
        self.recording_extension = max(0, int(seconds or 0))

    def set_advanced_settings(self,
                              max_black_frames: int = 5,
                              brightness_thresh: int = 10,
                              global_diff_thresh: int = 50,
                              min_solidity: float = 0.85):
        """
        Настройка параметров защиты от ложных срабатываний

        Args:
            max_black_frames: Максимум черных кадров перед игнорированием
            brightness_thresh: Порог яркости для валидного кадра
            global_diff_thresh: Порог глобальных изменений
            min_solidity: Минимальная solidity контура
        """
        self.max_black_frames = max_black_frames
        self.frame_validity_threshold = brightness_thresh
        self.global_diff_threshold = global_diff_thresh
        self.min_solidity = min_solidity

    def _is_gray_valid(self, gray: np.ndarray) -> bool:
        """Проверка валидности уже переведённого в grayscale кадра."""
        if gray is None or gray.size == 0:
            return False

        avg_brightness = float(cv2.mean(gray)[0])

        # Проверка на черный/белый кадр
        if avg_brightness < self.frame_validity_threshold or avg_brightness > 250:
            self.consecutive_black_frames += 1
            if self.consecutive_black_frames > self.max_black_frames:
                return False
        else:
            self.consecutive_black_frames = 0

            # Дополнительная проверка на "замороженный" кадр
            if self._last_valid_gray is not None:
                diff = cv2.absdiff(gray, self._last_valid_gray)
                if float(cv2.mean(diff)[0]) < 1.0:  # Почти идентичные кадры
                    return False

            self._last_valid_gray = gray.copy()

        return True

    def is_frame_valid(self, frame: np.ndarray) -> bool:
        """Расширенная проверка валидности кадра с анализом стабильности"""
        if frame is None or frame.size == 0:
            return False
        try:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        except cv2.error as e:
            Logger.err(f"OpenCV error: {e}")
            return False
        return self._is_gray_valid(gray)

    def set_original_frame(self, frame: np.ndarray):
        self.original_frame = frame

    def set_resized_frame(self, frame: np.ndarray):
        self.resized_frame = frame

    def _get_mask(self, roi: ROI, width: int, height: int) -> np.ndarray:
        key = (roi.id, width, height)
        mask = self._mask_cache.get(key)
        if mask is None:
            mask = roi.get_mask(width, height)
            self._mask_cache[key] = mask
        return mask

    def detect_changes(self, current_frame: np.ndarray, original_frame: np.ndarray) -> List[int]:
        """Детекция движения в ROI.

        Возвращает список id ROI с движением. Тяжёлые события с отрисовкой
        кадров создаются только при смене состояния в _update_movement_states,
        а не на каждой детекции.
        """
        if current_frame is None or current_frame.size == 0:
            return []

        self.set_original_frame(original_frame)
        self.set_resized_frame(current_frame)

        try:
            gray = cv2.cvtColor(current_frame, cv2.COLOR_BGR2GRAY)
        except cv2.error as e:
            Logger.err(f"OpenCV error in detect_changes: {e}")
            return []

        if not self._is_gray_valid(gray):
            return []

        try:
            gray = cv2.GaussianBlur(gray, (self.blur_size, self.blur_size), 0)
        except cv2.error as e:
            Logger.err(f"OpenCV error in detect_changes: {e}")
            return []

        previous = self._prev_gray
        self._prev_gray = gray
        if previous is None:
            return []

        self.frame_diff = cv2.absdiff(gray, previous)

        # Адаптивный порог
        _, threshold = cv2.threshold(self.frame_diff, self.threshold, 255, cv2.THRESH_BINARY)

        # Морфологические операции
        kernel = self._kernel
        threshold = cv2.morphologyEx(threshold, cv2.MORPH_OPEN, kernel)
        threshold = cv2.dilate(threshold, kernel, iterations=1)

        matched: set[int] = set()
        height, width = threshold.shape[:2]

        for roi in self.rois:
            if not roi.options.enabled:
                continue

            mask = self._get_mask(roi, width, height)
            roi_diff = cv2.bitwise_and(threshold, mask)

            # Фильтр по минимальной площади срабатывания (пиксели, не сумма 0/255)
            if cv2.countNonZero(roi_diff) < roi.options.min_area * 0.5:
                continue

            contours, _ = cv2.findContours(roi_diff, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            changes = self._process_contours(contours, roi.options)

            if changes:
                # Дополнительная проверка устойчивости изменений
                if roi.id in self.active_movements or self._is_real_movement(changes, roi):
                    matched.add(roi.id)

        self._update_movement_states(matched)
        self._update_recording_state(matched)
        return list(matched)

    def _is_real_movement(self, changes: List[dict], roi: ROI) -> bool:
        """Проверка что изменения соответствуют реальному движению"""
        total_area = sum(c['area'] for c in changes)

        # 1. Проверка по минимальной площади
        if total_area < roi.options.min_area:
            return False

        # 2. Проверка стабильности во времени
        last_movement_time = self.last_movement_time.get(roi.id)
        if last_movement_time is not None:  # Добавьте проверку на None
            time_since_last = (datetime.now() - last_movement_time).total_seconds()
            if time_since_last < 0.5:  # Слишком частые срабатывания
                return False

        # 3. Проверка соотношения сигнал/шум
        mean_diffs = [c.get('mean_diff', 0) for c in changes]
        avg_diff = np.mean(mean_diffs) if mean_diffs else 0
        if avg_diff < self.threshold * roi.options.sensitivity:
            return False

        return True

    def _update_movement_states(self, current_movements: set[int]) -> None:
        """Обновление состояний движения с временными задержками"""
        now = datetime.now()

        # Обновление активных движений
        for roi_id in current_movements:
            self.last_movement_time[roi_id] = now
            if roi_id not in self.active_movements:
                # Требуется несколько последовательных обнаружений
                if roi_id in self._pending_movements:
                    self._pending_movements[roi_id] += 1
                    if self._pending_movements[roi_id] >= 2:  # 2 последовательных обнаружения
                        self.active_movements.add(roi_id)

                        if not self.triggered:
                            self.triggered = True

                        event = ROIDetectionEvent(
                            event=ROIEventType.MOTION_START,
                            roi=self.get_roi(roi_id),
                            camera=self.camera,
                            changes=[],
                            timestamp=now,
                            frame=self.draw_rois(self.resized_frame),
                            original=self.original_frame
                        )
                        self._trigger_motion_start(event)
                        Logger.debug(f"🏃 [{self.camera.name}] Подтверждено движение в ROI {roi_id}", LoggerType.CAMERAS)
                else:
                    self._pending_movements[roi_id] = 1
            else:
                self._pending_movements.pop(roi_id, None)

        # Очистка устаревших состояний
        for roi_id in list(self._pending_movements.keys()):
            if (now - self.last_movement_time.get(roi_id, now)).total_seconds() > 1.0:
                self._pending_movements.pop(roi_id, None)

        # Завершение движений
        for roi_id in list(self.active_movements):
            if roi_id not in current_movements:
                elapsed = (now - self.last_movement_time.get(roi_id, now)).total_seconds()
                if elapsed > self.recording_extension:
                    self.active_movements.remove(roi_id)

                    event = ROIDetectionEvent(
                        event=ROIEventType.MOTION_END,
                        roi=self.get_roi(roi_id),
                        camera=self.camera,
                        changes=[],
                        timestamp=now,
                        frame=self.draw_rois(self.resized_frame),
                        original=self.original_frame
                    )
                    self._trigger_motion_end(event)

                    Logger.debug(f"🏃 [{self.camera.name}] Движение завершено в ROI {roi_id}", LoggerType.CAMERAS)

    def _process_contours(self, contours, settings: ROISettings) -> List[dict]:
        """Обработка и фильтрация контуров с учетом чувствительности ROI"""
        changes = []

        # Рассчитываем динамический порог на основе чувствительности
        # Чем выше sensitivity, тем выше порог (меньше чувствительность)
        dynamic_threshold = int(self.threshold * settings.sensitivity)

        for contour in contours:
            area = cv2.contourArea(contour)
            if area < settings.min_area:
                continue

            x, y, w, h = cv2.boundingRect(contour)
            if w <= 0 or h <= 0:
                continue

            # Дополнительная проверка на значимость изменения
            # Основанная на чувствительности. Маску считаем только в
            # пределах bbox контура, а не на весь кадр.
            contour_mask = np.zeros((h, w), np.uint8)
            shifted = contour - np.array([[[x, y]]], dtype=contour.dtype)
            cv2.drawContours(contour_mask, [shifted], -1, 255, -1)
            mean_diff = cv2.mean(self.frame_diff[y:y + h, x:x + w], contour_mask)[0]

            if mean_diff < dynamic_threshold:
                continue

            aspect_ratio = w / max(1, h)
            if not (settings.min_aspect_ratio <= aspect_ratio <= settings.max_aspect_ratio):
                continue

            solidity = self._calculate_solidity(contour, area)
            if solidity < self.min_solidity:
                continue

            changes.append({
                'bbox': (x, y, w, h),
                'area': area,
                'aspect_ratio': aspect_ratio,
                'solidity': solidity,
                'mean_diff': mean_diff  # Добавляем информацию о значимости изменения
            })
        return changes

    def _calculate_solidity(self, contour, area: float | None = None) -> float:
        """Вычисление solidity контура"""
        hull = cv2.convexHull(contour)
        hull_area = cv2.contourArea(hull)
        if area is None:
            area = cv2.contourArea(contour)
        return float(area) / hull_area if hull_area > 0 else 0

    def _update_recording_state(self, current_movements: set[int]) -> None:
        """Обновление состояния записи"""

        now = datetime.now()

        if not self.recording and current_movements:
            if self.triggered:
                self.recording = True
                self.recording_start_time = datetime.now()
                active_names = [roi.name for roi in self.rois if roi.id in current_movements]
                rois = [roi for roi in self.rois if roi.id in current_movements]

                event = ROIRecordEvent(
                    event=ROIEventType.MOTION_START,
                    rois=rois,
                    camera=self.camera,
                    timestamp=now,
                    frame=self.resized_frame,
                    original=self.original_frame
                )
                self._trigger_recording_start(event)

                Logger.debug(f"[{self.camera.name}]🔴️ НАЧАЛО ЗАПИСИ! Активированы ROI: {active_names}",
                             LoggerType.CAMERAS)

        elif self.recording and not self.active_movements:
            if self.triggered:
                duration = (datetime.now() - self.recording_start_time).total_seconds()

                event = ROIRecordEvent(
                    event=ROIEventType.MOTION_START,
                    camera=self.camera,
                    timestamp=now,
                    duration=duration,
                    frame=self.resized_frame,
                    original=self.original_frame
                )
                self._trigger_recording_end(event)

                Logger.debug(f"⬛ [{self.camera.name}] ️КОНЕЦ ЗАПИСИ! Длительность: {duration:.1f} сек",
                             LoggerType.CAMERAS)
                self.recording = False
                self.recording_start_time = None
                self.triggered = False

    def draw_rois(self, frame: np.ndarray, changes: List[ROIDetectionEvent] = None,
                  roi_id: int | None = None) -> np.ndarray:
        """
        Отрисовка ROI и изменений на кадре

        Args:
            frame: Входной кадр
            changes: Список изменений для визуализации

        Returns:
            np.ndarray: Кадр с визуализацией
        """
        # Копия нужна только когда реально есть что рисовать: события
        # создаются редко, но сохраняем исходный self.resized_frame целым.
        active = [
            roi for roi in self.rois
            if roi.id in self.active_movements and (roi_id is None or roi.id == roi_id)
        ]
        if not active and not changes:
            return frame
        frame = frame.copy()

        if active:
            overlay = frame.copy()
            for roi in active:
                pts = roi.scaled_points(frame.shape[1], frame.shape[0])
                cv2.fillPoly(overlay, [pts], roi.bgr_color)
                cv2.polylines(overlay, [pts], True, (0, 255, 255), 3)
            cv2.addWeighted(overlay, 0.3, frame, 0.7, 0, frame)

        if changes:
            for change in changes:
                for obj in change.changes:
                    x, y, w, h = obj["bbox"]
                    cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 255), 2)

        # status_text = f"Recording: {'ON' if self.recording else 'OFF'}"
        # cv2.putText(frame, status_text, (10, 20),
        #             cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1)

        return frame

    def get_roi(self, roi_id: int) -> Optional[ROI]:
        """Получение ROI по ID"""
        return next((r for r in self.rois if r.id == roi_id), None)

    def add_roi(self, roi: ROI) -> bool:
        """Добавление новой ROI"""
        if any(r.id == roi.id for r in self.rois):
            return False
        try:
            self.rois.append(ROI(**roi.model_dump()))
            self.last_movement_time[roi.id] = None
            self._mask_cache.clear()
            return True
        except Exception as e:
            Logger.err(f"[{self.camera.name}] Ошибка валидации ROI: {e}", LoggerType.CAMERAS)
            return False

    # Основные методы обновления ROI
    def update_roi(self, roi_id: int, new_data: ROI) -> bool:
        """Обновление ROI по ID с валидацией"""
        for i, roi in enumerate(self.rois):
            if roi.id == roi_id:
                try:
                    # Сохраняем текущее состояние активности
                    was_active = roi.id in self.active_movements

                    # Обновляем ROI с валидацией
                    self.rois[i] = ROI(**new_data.model_dump())
                    self._mask_cache.clear()

                    # Восстанавливаем состояние активности
                    if was_active:
                        self.active_movements.add(roi_id)
                    else:
                        self.active_movements.discard(roi_id)

                    return True
                except Exception as e:
                    Logger.err(f"[{self.camera.name}] Ошибка валидации ROI: {e}", LoggerType.CAMERAS)
                    return False
        return False

    def update_rois_by_ids(self, area_ids: List[int]):
        """Обновляет только конкретные ROI без полной перезагрузки"""
        with write_session() as session:
            Logger.debug(f'Start update rois by ids: {area_ids}')
            # ОДИН запрос вместо множественных
            areas = session.exec(
                select(CameraAreaEntity)
                .where(col(CameraAreaEntity.id).in_(area_ids))
            ).all()

            current_roi_ids = {roi.id for roi in self.rois}

            for area in areas:
                roi_data = ROI(
                    id=area.id,
                    name=area.name or f'ROI {area.id}',
                    points=area.points,
                    camera_id=area.camera_id,
                    color=area.color or "#29B3A85A",
                    options=ROISettings.model_validate(area.options) if area.options else ROISettings()
                )

                if area.id in current_roi_ids:
                    self.update_roi(area.id, roi_data)
                    Logger.debug(f'Update roi: #{area.id}')
                else:
                    self.add_roi(roi_data)
                    Logger.debug(f'Add roi: #{area.id}')

    def update_all_rois(self, new_rois: List["CameraAreaBaseModel"]) -> bool:
        """Полное обновление всех ROI с сохранением состояния"""
        try:
            # Сохраняем текущие активные ROI
            active_ids = self.active_movements.copy()

            # Валидируем новые ROI
            # validated_rois = [ROI(**roi.model_dump()) for roi in new_rois]

            # Обновляем список ROI
            # self.rois = validated_rois

            self.rois = []
            self._mask_cache.clear()
            for area in new_rois:
                roi = ROI(
                    id=area.id,
                    name=area.name or f'ROI {area.id}',
                    points=area.points,
                    camera_id=area.camera_id,
                    color=area.color or "#29B3A85A"
                )
                if area.options is not None:
                    roi.options = ROISettings.model_validate(area.options)
                self.rois.append(roi)

            # Восстанавливаем активные ROI
            self.active_movements = {id for id in active_ids
                                     if any(r.id == id for r in self.rois)}

            return True
        except Exception as e:
            Logger.err(f"[{self.camera.name}] Ошибка валидации ROI: {e}", LoggerType.CAMERAS)
            return False

    def remove_roi(self, roi_id: int) -> bool:
        """Удаление ROI"""
        for i, roi in enumerate(self.rois):
            if roi.id == roi_id:
                self.rois.pop(i)
                self.last_movement_time.pop(roi_id, None)
                self.active_movements.discard(roi_id)
                self._mask_cache.clear()
                return True
        return False
