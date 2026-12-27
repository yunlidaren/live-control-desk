"""全局桌面 UI 样式表（针对 Windows 10 / Windows 11 微软雅黑显示深度优化）。"""

from __future__ import annotations

APP_STYLESHEET = """
QMainWindow, QDialog {
    background-color: #F4F6FA;
    color: #1E293B;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", sans-serif;
    font-size: 13px;
}

QGroupBox {
    background-color: #FFFFFF;
    border: 1px solid #DCE3EE;
    border-radius: 8px;
    margin-top: 10px;
    padding: 12px 10px 10px 10px;
    font-weight: bold;
    color: #0F172A;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
    color: #1E3A8A;
}

QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QDateEdit, QSpinBox {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 5px 8px;
    color: #0F172A;
    selection-background-color: #2563EB;
    selection-color: #FFFFFF;
}

QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QDateEdit:focus {
    border: 1.5px solid #2563EB;
}

QPushButton {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 6px 12px;
    color: #1E293B;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #F1F5F9;
    border-color: #94A3B8;
}

QPushButton:pressed {
    background-color: #E2E8F0;
}

QPushButton:disabled {
    background-color: #F1F5F9;
    color: #94A3B8;
    border-color: #E2E8F0;
}

QPushButton[role="primary"] {
    background-color: #2563EB;
    border-color: #1D4ED8;
    color: #FFFFFF;
    font-weight: bold;
}

QPushButton[role="primary"]:hover {
    background-color: #1D4ED8;
}

QPushButton[role="ai"] {
    background-color: #4F46E5;
    border-color: #4338CA;
    color: #FFFFFF;
    font-weight: bold;
}

QPushButton[role="ai"]:hover {
    background-color: #4338CA;
}

QPushButton[role="success"] {
    background-color: #16A34A;
    border-color: #15803D;
    color: #FFFFFF;
    font-weight: bold;
}

QPushButton[role="success"]:hover {
    background-color: #15803D;
}

QPushButton[role="danger"] {
    background-color: #FEF2F2;
    border-color: #FECACA;
    color: #DC2626;
}

QPushButton[role="danger"]:hover {
    background-color: #FEE2E2;
    border-color: #F87171;
}

QTableWidget {
    background-color: #FFFFFF;
    alternate-background-color: #F8FAFC;
    border: 1px solid #DCE3EE;
    border-radius: 6px;
    gridline-color: #E2E8F0;
    selection-background-color: #DBEAFE;
    selection-color: #0F172A;
}

QHeaderView::section {
    background-color: #F1F5F9;
    color: #334155;
    font-weight: bold;
    padding: 6px 8px;
    border: none;
    border-right: 1px solid #E2E8F0;
    border-bottom: 1px solid #CBD5E1;
}

QTabWidget::pane {
    border: 1px solid #DCE3EE;
    border-radius: 6px;
    background: #FFFFFF;
}

QTabBar::tab {
    background: #E2E8F0;
    color: #475569;
    padding: 7px 14px;
    margin-right: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-weight: 500;
}

QTabBar::tab:selected {
    background: #FFFFFF;
    color: #1D4ED8;
    font-weight: bold;
}
"""
