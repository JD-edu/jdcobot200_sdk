#!/usr/bin/env python3
"""JDCobot200 수동 티칭 및 위치 재생 앱."""

from __future__ import annotations

import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk


# 201~218 하드웨어 예제에서 사용하는 MiniFeetechDriver를 그대로 사용합니다.
ROOT = Path(__file__).resolve().parents[1]
HARDWARE_DIR = ROOT / "1_jdcobot200_hardware_control"
sys.path.insert(0, str(HARDWARE_DIR))
from motor_control import MiniFeetechDriver  # noqa: E402


# 사용자 요청에 따라 통신 설정은 하드코딩합니다.
SERIAL_PORT = "/dev/ttyACM0"
BAUDRATE = 1_000_000
MOTOR_IDS = (1, 2, 3, 4, 5, 6)  # 6번은 그리퍼
HOME_CENTER = 2048
CONTROL_PERIOD_MS = 30
MOVE_DURATION = 2.0
CALIBRATION_FILE = ROOT / "config" / "jdcobot200" / "offsets.txt"


def load_home_positions() -> dict[int, int]:
    """공유 offsets.txt에서 모터별 홈 목표값을 읽습니다."""
    offsets = {motor_id: 0 for motor_id in MOTOR_IDS}
    try:
        for line in CALIBRATION_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            motor_id_text, offset_text = line.split("=", 1)
            motor_id = int(motor_id_text.strip())
            if motor_id in offsets:
                offsets[motor_id] = int(offset_text.strip())
    except (OSError, ValueError) as exc:
        print(f"홈 오프셋을 읽지 못했습니다({exc}). 오프셋 0을 사용합니다.")
    return {motor_id: max(0, min(4095, HOME_CENTER + offset)) for motor_id, offset in offsets.items()}


class TeachingApp:
    """수동 티칭, 위치 저장, 위치 재생, 홈 이동을 제공하는 GUI."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("JDCobot200 수동 티칭")
        self.root.geometry("720x520")
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self.driver = MiniFeetechDriver(port=SERIAL_PORT, baudrate=BAUDRATE)
        self.home_positions = load_home_positions()
        self.saved_positions: list[tuple[int, ...]] = []
        self.move_started_at = 0.0
        self.move_from: tuple[int, ...] | None = None
        self.move_to: tuple[int, ...] | None = None
        self.saved_index: int | None = None
        self.closed = False

        self.status = tk.StringVar(value="수동 티칭을 시작하려면 로봇암을 받친 상태에서 서보 릴리스를 누르세요.")
        self.position_text = tk.StringVar(value="현재 위치: 읽는 중...")
        self._build_widgets()
        self.refresh_position()

    def _build_widgets(self) -> None:
        main = ttk.Frame(self.root, padding=16)
        main.pack(fill="both", expand=True)
        ttk.Label(main, text="JDCobot200 수동 티칭", font=("TkDefaultFont", 16, "bold")).pack(anchor="w")
        ttk.Label(main, text=f"Serial: {SERIAL_PORT} / {BAUDRATE} bps").pack(anchor="w", pady=(4, 12))

        button_row = ttk.Frame(main)
        button_row.pack(fill="x", pady=(0, 12))
        self.release_button = ttk.Button(button_row, text="서보 릴리스", command=self.release_servos)
        self.release_button.pack(side="left", padx=(0, 8))
        self.save_button = ttk.Button(button_row, text="현재 위치 저장", command=self.save_current_position)
        self.save_button.pack(side="left", padx=(0, 8))
        self.run_button = ttk.Button(button_row, text="저장 위치 실행", command=self.run_saved_positions)
        self.run_button.pack(side="left", padx=(0, 8))
        self.home_button = ttk.Button(button_row, text="홈 이동", command=self.go_home)
        self.home_button.pack(side="left", padx=(0, 8))
        self.delete_button = ttk.Button(button_row, text="목록 삭제", command=self.delete_selected)
        self.delete_button.pack(side="left")

        ttk.Label(main, textvariable=self.position_text).pack(anchor="w", pady=(0, 8))
        ttk.Label(main, text="저장된 위치 목록 (관절 1~5, 그리퍼 6)").pack(anchor="w")
        list_frame = ttk.Frame(main)
        list_frame.pack(fill="both", expand=True, pady=(4, 10))
        self.position_list = tk.Listbox(list_frame, height=12, exportselection=False)
        self.position_list.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(list_frame, orient="vertical", command=self.position_list.yview)
        scrollbar.pack(side="right", fill="y")
        self.position_list.configure(yscrollcommand=scrollbar.set)
        ttk.Label(main, textvariable=self.status, foreground="#174a7e", wraplength=680).pack(anchor="w")

    def release_servos(self) -> None:
        for motor_id in MOTOR_IDS:
            self.driver.set_torque(motor_id, False)
            time.sleep(0.01)
        self.status.set("로봇암과 그리퍼의 토크를 해제했습니다. 손으로 자세를 맞춘 후 현재 위치를 저장하세요.")

    def read_positions(self) -> tuple[int, ...] | None:
        values = []
        for motor_id in MOTOR_IDS:
            position = self.driver.get_position(motor_id)
            if position is None:
                return None
            values.append(position)
        return tuple(values)

    def refresh_position(self) -> None:
        if self.closed:
            return
        positions = self.read_positions()
        if positions is None:
            self.position_text.set("현재 위치: 통신 오류")
        else:
            joints = ", ".join(map(str, positions[:-1]))
            self.position_text.set(f"관절 1~5: {joints} / 그리퍼 6: {positions[-1]}")
        self.root.after(150, self.refresh_position)

    def save_current_position(self) -> None:
        positions = self.read_positions()
        if positions is None:
            messagebox.showerror("위치 읽기 실패", "모든 모터의 현재 위치를 읽지 못했습니다.")
            return
        self.saved_positions.append(positions)
        index = len(self.saved_positions)
        self.position_list.insert("end", f"{index:02d}: " + ", ".join(map(str, positions)))
        self.status.set(f"위치 {index}번을 저장했습니다.")

    def start_move(self, target: tuple[int, ...], saved_index: int | None = None) -> None:
        current = self.read_positions()
        if current is None:
            self._set_buttons("normal")
            self.status.set("시작 위치를 읽지 못해 이동을 중단했습니다.")
            messagebox.showerror("위치 읽기 실패", "이동 시작 위치를 읽지 못했습니다.")
            return
        # 이전 목표로 튀지 않도록 현재 위치를 목표로 설정한 뒤 토크를 켭니다.
        for motor_id, position in zip(MOTOR_IDS, current):
            self.driver.set_position(motor_id, position)
            self.driver.set_torque(motor_id, True)
        self.move_from = current
        self.move_to = target
        self.move_started_at = time.monotonic()
        self.saved_index = saved_index
        self._set_buttons("disabled")
        self.status.set("로봇암 이동 중...")
        self._move_tick()

    def _move_tick(self) -> None:
        if self.closed or self.move_from is None or self.move_to is None:
            return
        progress = min(1.0, (time.monotonic() - self.move_started_at) / MOVE_DURATION)
        # 218번 예제의 smoothstep과 같은 부드러운 가감속 프로파일입니다.
        alpha = progress * progress * (3.0 - 2.0 * progress)
        for motor_id, start, target in zip(MOTOR_IDS, self.move_from, self.move_to):
            self.driver.set_position(motor_id, round(start + (target - start) * alpha))
        if progress < 1.0:
            self.root.after(CONTROL_PERIOD_MS, self._move_tick)
            return
        self._finish_move()

    def _finish_move(self) -> None:
        index = self.saved_index
        self.move_from = None
        self.move_to = None
        self.saved_index = None
        if index is None:
            self.status.set("홈 도착 및 프리즈 완료.")
        elif index + 1 < len(self.saved_positions):
            next_index = index + 1
            self.start_move(self.saved_positions[next_index], next_index)
            return
        else:
            self.status.set("저장된 모든 위치의 실행이 완료되었습니다.")
        self._set_buttons("normal")

    def run_saved_positions(self) -> None:
        if not self.saved_positions:
            messagebox.showinfo("저장 위치 없음", "먼저 현재 위치를 하나 이상 저장하세요.")
            return
        self.start_move(self.saved_positions[0], 0)

    def go_home(self) -> None:
        self.start_move(tuple(self.home_positions[motor_id] for motor_id in MOTOR_IDS))

    def delete_selected(self) -> None:
        selected = self.position_list.curselection()
        if not selected:
            return
        index = selected[0]
        del self.saved_positions[index]
        self.position_list.delete(index)
        self.position_list.delete(0, "end")
        for row, positions in enumerate(self.saved_positions):
            self.position_list.insert(row, f"{row + 1:02d}: " + ", ".join(map(str, positions)))
        self.status.set("선택한 위치를 삭제했습니다.")

    def _set_buttons(self, state: str) -> None:
        for button in (self.release_button, self.save_button, self.run_button, self.home_button, self.delete_button):
            button.configure(state=state)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            # 종료 시에도 로봇을 놓치지 않도록 마지막 상태에서 프리즈합니다.
            positions = self.read_positions()
            if positions is not None:
                for motor_id, position in zip(MOTOR_IDS, positions):
                    self.driver.set_position(motor_id, position)
                    self.driver.set_torque(motor_id, True)
        finally:
            self.driver.close()
            self.root.destroy()


def main() -> None:
    root = tk.Tk()
    try:
        TeachingApp(root)
    except Exception as exc:
        root.destroy()
        raise RuntimeError(f"로봇 연결 또는 GUI 초기화 실패: {exc}") from exc
    root.mainloop()


if __name__ == "__main__":
    main()
