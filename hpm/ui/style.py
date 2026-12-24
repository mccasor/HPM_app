import os

from PySide6.QtWidgets import QProxyStyle, QStyle

SPACING = 8   # between nearby controls; between groups addSpacing(SPACING) is added, i.e. 16px


class Style(QProxyStyle):
    """Fusion with the same layout spacing everywhere (Fusion uses 6px by itself)."""

    def __init__(self):
        super().__init__("Fusion")

    def pixelMetric(self, metric, option=None, widget=None):
        if metric in (QStyle.PixelMetric.PM_LayoutHorizontalSpacing, QStyle.PixelMetric.PM_LayoutVerticalSpacing):
            return SPACING
        return super().pixelMetric(metric, option, widget)

STYLE_TEMPLATE = """
/* macOS style (dark mode). A single system for the whole app:
   Apple system colors: accent #0a84ff, red #ff453a, green #30d158, yellow #ffd60a
   text 88% / secondary 55% / tertiary 35%; surfaces = transparent white on #1e1e1e
   buttons, segments and drop-downs as capsules: 28px (compact 24px); icon-only buttons 28x28
   text fields radius 8; cards radius 12; large choices in dialogs 40px radius 10
   8px between nearby controls, 16px between groups, 16px inside cards.
   min-height is the height of the content: + 2px of border. */
* { font-size: 13px; color: rgba(255, 255, 255, 0.88); }
QMainWindow, QDialog, QWidget { background: #1e1e1e; }
QScrollArea { border: none; }
QScrollArea, QScrollArea > QWidget > QWidget { background: #1e1e1e; }
QStatusBar { background: #1e1e1e; color: rgba(255, 255, 255, 0.35); font-size: 11px; }
QStatusBar::item { border: none; }
#backupNotice { background: transparent; border: none; color: #ff9f0a; font-size: 11px; min-height: 0; padding: 0 8px; }
#cardNotice { background: transparent; border: none; color: #409cff; font-size: 11px; min-height: 0; padding: 0 8px; }
#version { background: transparent; color: rgba(255, 255, 255, 0.55); font-size: 11px; padding-right: 6px; }
QMenuBar { background: #1e1e1e; color: rgba(255, 255, 255, 0.88); }
QMenuBar::item { background: transparent; padding: 4px 10px; border-radius: 6px; }
QMenuBar::item:selected { background: rgba(255, 255, 255, 0.10); }
QMenu { background: #2c2c2e; color: rgba(255, 255, 255, 0.88); border: 1px solid rgba(255, 255, 255, 0.10);
        border-radius: 8px; padding: 4px; }
QMenu::item { padding: 5px 24px 5px 12px; border-radius: 5px; }
QMenu::item:selected { background: #0a84ff; color: #ffffff; }
QMenu::item:disabled { color: rgba(255, 255, 255, 0.35); }
QMenu::separator { height: 1px; background: rgba(255, 255, 255, 0.10); margin: 4px 8px; }
#shortcutKeys { color: rgba(255, 255, 255, 0.55); font-family: Menlo, Consolas, monospace; }
QToolTip { background: #2c2c2e; color: rgba(255, 255, 255, 0.92); border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 6px; padding: 4px 8px; }

#nav { background: #252525; border: none; border-right: 1px solid rgba(0, 0, 0, 0.6); padding-top: 12px;
    outline: 0; }
#nav::item { padding: 6px 10px; margin: 1px 10px; border-radius: 6px; color: rgba(255, 255, 255, 0.85); }
#nav::item:selected { background: rgba(255, 255, 255, 0.10); color: #ffffff; }
#nav::item:hover:!selected { background: rgba(255, 255, 255, 0.05); }

QPushButton { background: rgba(255, 255, 255, 0.10); border: 1px solid transparent; border-radius: 14px;
    padding: 0 14px; min-height: 26px; }
QPushButton:hover { background: rgba(255, 255, 255, 0.15); }
QPushButton:pressed { background: rgba(255, 255, 255, 0.20); }
QPushButton:disabled { background: rgba(255, 255, 255, 0.05); color: rgba(255, 255, 255, 0.25); }
QPushButton#primary { background: #0a84ff; color: white; font-weight: 600; }
QPushButton#primary:hover { background: #2a95ff; }
QPushButton#primary:pressed { background: #0071e3; }
QPushButton#primary:disabled { background: rgba(10, 132, 255, 0.35); color: rgba(255, 255, 255, 0.45); }
QPushButton:focus, QToolButton:focus { border-color: #0a84ff; }
QPushButton#primary:focus { border-color: rgba(255, 255, 255, 0.70); }
QPushButton#danger { color: #ff453a; }
QPushButton#danger:hover { background: rgba(255, 69, 58, 0.22); color: #ff6961; }
QPushButton#danger:disabled { color: rgba(255, 69, 58, 0.35); }
QPushButton[compact="true"] { padding: 0 12px; min-height: 22px; border-radius: 12px; font-size: 12px; }
QPushButton#crumb { background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 0 6px;
    color: rgba(255, 255, 255, 0.55); font-size: 13px; }
QPushButton#crumb:hover { background: rgba(255, 255, 255, 0.08); color: rgba(255, 255, 255, 0.88); }
QPushButton#crumb:focus { border-color: #0a84ff; }
QPushButton#crumb:disabled { background: transparent; color: rgba(255, 255, 255, 0.88); font-weight: 600; }
#crumbSep { color: rgba(255, 255, 255, 0.25); font-size: 13px; }

#segmented { background: rgba(255, 255, 255, 0.08); border-radius: 14px; }
QToolButton#segment { background: transparent; border: 1px solid transparent; border-radius: 12px;
    padding: 0 9px; min-height: 22px; max-height: 22px; color: rgba(255, 255, 255, 0.75); }
QToolButton#segment:checked { background: rgba(255, 255, 255, 0.24); color: #ffffff; font-weight: 600; }
QToolButton#segment:hover:!checked { color: #ffffff; }
QToolButton#segment:focus { border-color: #0a84ff; }
QToolButton#segment:disabled { background: transparent; color: rgba(255, 255, 255, 0.25); }
QToolButton#trashBtn { background: rgba(255, 255, 255, 0.10); border: 1px solid transparent; border-radius: 14px;
    padding: 0; }
QToolButton#trashBtn:hover { background: rgba(255, 69, 58, 0.30); }
QToolButton#trashBtn:focus { border-color: #0a84ff; }
QToolButton#trashBtn:disabled { background: rgba(255, 255, 255, 0.04); }

QLineEdit, QComboBox, QPlainTextEdit { background: rgba(255, 255, 255, 0.07); border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 8px; padding: 0 10px; selection-background-color: #0a84ff; }
QLineEdit { min-height: 26px; }
QComboBox { min-height: 26px; border-radius: 14px; padding: 0 12px; background: rgba(255, 255, 255, 0.10);
    border-color: transparent; }
QComboBox:hover { background: rgba(255, 255, 255, 0.15); }
QPlainTextEdit { padding: 6px 10px; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox::down-arrow { image: url(%CHEVRON%); width: 10px; height: 10px; }
QComboBox QAbstractItemView { background: #2c2c2e; border: 1px solid rgba(255, 255, 255, 0.10); border-radius: 8px;
    padding: 4px; outline: 0; selection-background-color: #0a84ff; }
QLineEdit:focus, QPlainTextEdit:focus { border-color: #0a84ff; }
QComboBox:focus { border-color: #0a84ff; }

QGroupBox { background: rgba(255, 255, 255, 0.05); border: 1px solid rgba(255, 255, 255, 0.06); border-radius: 12px;
    margin-top: 26px; padding: 16px; }
QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 4px; top: 2px; padding: 0;
    color: rgba(255, 255, 255, 0.55); font-weight: 600; background: transparent; }
QGroupBox QLabel, QGroupBox QCheckBox, QGroupBox QRadioButton { background: transparent; }
QGroupBox QLineEdit, QGroupBox QPlainTextEdit { background: rgba(255, 255, 255, 0.07); }
QGroupBox QComboBox { background: rgba(255, 255, 255, 0.10); }
QCheckBox, QRadioButton { spacing: 8px; }
QCheckBox::indicator, QRadioButton::indicator { width: 14px; height: 14px; border: 1px solid rgba(255, 255, 255, 0.25);
    background: rgba(255, 255, 255, 0.08); }
QCheckBox::indicator { border-radius: 4px; }
QRadioButton::indicator { border-radius: 8px; }
QCheckBox::indicator:hover, QRadioButton::indicator:hover { border-color: rgba(255, 255, 255, 0.45); }
QCheckBox:focus, QRadioButton:focus { color: #ffffff; }
QCheckBox::indicator:focus, QRadioButton::indicator:focus { border: 1px solid #0a84ff; }
QCheckBox::indicator:checked { background: #0a84ff; border-color: #0a84ff; image: url(%CHECK%); }
QRadioButton::indicator:checked { background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
    stop:0 white, stop:0.32 white, stop:0.42 #0a84ff, stop:1 #0a84ff); border-color: #0a84ff; }
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled { background: rgba(255, 255, 255, 0.03);
    border-color: rgba(255, 255, 255, 0.10); }

QProgressBar { background: rgba(255, 255, 255, 0.10); border: none; border-radius: 3px; max-height: 6px; }
QProgressBar::chunk { background: #0a84ff; border-radius: 3px; }

QListView { background: #1e1e1e; border: none; outline: 0; }
QTreeWidget { background: #252525; border: none; border-right: 1px solid rgba(0, 0, 0, 0.6); padding: 8px; outline: 0; }
QTreeWidget::item { padding: 5px 4px; border-radius: 6px; }
QTreeWidget::item:selected { background: rgba(255, 255, 255, 0.10); color: white; }
QSplitter::handle { background: rgba(0, 0, 0, 0.6); width: 1px; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: rgba(255, 255, 255, 0.22); border-radius: 3px; min-height: 30px;
    margin: 2px 2px 2px 2px; }
QScrollBar::handle:vertical:hover { background: rgba(255, 255, 255, 0.38); }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 0; }
QScrollBar::handle:horizontal { background: rgba(255, 255, 255, 0.22); border-radius: 3px; min-width: 30px; margin: 2px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QSlider::groove:horizontal { height: 4px; background: rgba(255, 255, 255, 0.15); border-radius: 2px; }
QSlider::handle:horizontal { background: #f2f2f2; width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; }
QSlider::handle:horizontal:focus { background: #ffffff; border: 1px solid #0a84ff; }
QSlider::sub-page:horizontal { background: #0a84ff; border-radius: 2px; }
QSlider::handle:horizontal:disabled { background: #5a5a5c; }
QSlider::sub-page:horizontal:disabled { background: rgba(255, 255, 255, 0.15); }

#datePopup { background: rgba(40, 40, 42, 230); color: white; border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 16px; padding: 6px 16px; font-size: 15px; font-weight: 600; }
#rootLabel { color: rgba(255, 255, 255, 0.55); }
#viewCount { color: rgba(255, 255, 255, 0.55); }
#emptyHint { color: rgba(255, 255, 255, 0.35); font-size: 17px; }
#pageTitle { font-size: 26px; font-weight: 700; color: #ffffff; }
#hint { color: rgba(255, 255, 255, 0.55); }
#percent { color: rgba(255, 255, 255, 0.75); background: transparent; }
#preview { color: #64d2ff; font-family: Menlo, Consolas, monospace; font-size: 12px; }
#warn { color: #ff9f0a; }
#selectionBar { background: rgba(10, 132, 255, 0.16); border-bottom: 1px solid rgba(10, 132, 255, 0.30); }
#changesBar { background: rgba(255, 255, 255, 0.06); border-bottom: 1px solid rgba(255, 255, 255, 0.10); }
#changesBar QLabel { background: transparent; }
#selectionBar QLabel { color: #ffffff; font-weight: 600; background: transparent; }
#runBar { background: #252525; border-top: 1px solid rgba(0, 0, 0, 0.6); }
#runBar QLabel { background: transparent; }
QToolButton#disclosure { background: transparent; border: none; color: #409cff; padding: 2px 0; min-height: 0; }
QToolButton#disclosure:hover { color: #6cb4ff; }
#emptyTitle { font-size: 20px; font-weight: 700; color: #ffffff; }

#viewer, #viewer QStackedWidget, #viewer QVideoWidget { background: #000000; }
#viewer #viewerBar { background: #1e1e1e; border-bottom: 1px solid rgba(0, 0, 0, 0.6); }
#selectionButtons { background: transparent; }
#slideCaption { background: rgba(0, 0, 0, 0.55); color: #ffffff; font-size: 16px; border-radius: 10px;
    padding: 8px 14px; }
#viewerTitle { font-size: 13px; font-weight: 600; color: #ffffff; }
#viewerCounter { color: rgba(255, 255, 255, 0.55); }
QPushButton#viewerNav, QPushButton#iconBtn { padding: 0; }
QPushButton#viewerNav { font-size: 20px; font-weight: 500; padding-bottom: 2px; }
#viewerBar QLabel { background: transparent; }

QPushButton#drawerTab { background: #252525; border: none; border-radius: 0; padding: 0; min-height: 0;
    border-top-left-radius: 10px; border-bottom-left-radius: 10px; }
QPushButton#drawerTab:hover { background: #3a3a3a; }
#drawerArrow { background: transparent; color: #ffffff; font-size: 20px; font-weight: 600; }
#drawerCount { background: #ffd60a; color: #1e1e1e; font-size: 12px; font-weight: 700; border-radius: 9px; }
#drawerPanel { background: #252525; }
#drawerPanel QLabel, #drawerList, #drawerScroll { background: transparent; border: none; }
#drawerTitle { font-size: 14px; font-weight: 700; color: #ffffff; }
#drawerChip { background: rgba(255, 214, 10, 0.16); border: 1px solid rgba(255, 214, 10, 0.30); border-radius: 15px; }
#drawerChip QLabel { color: #ffd60a; }
QPushButton#drawerAdd { text-align: left; padding: 0 14px; border-radius: 15px; }

#tagTitle { font-weight: 700; font-size: 15px; color: #ffffff; padding-bottom: 4px; }
#tagHeader { font-size: 15px; font-weight: 700; color: #ffffff; padding: 12px 16px; }
#tagSide { background: #252525; }
#tagSide QLabel, #tagSide QCheckBox, #tagSide #tagList { background: transparent; }
#tagSide QLineEdit { background: rgba(255, 255, 255, 0.07); }
#tagList { background: transparent; border: none; outline: 0; }
#tagList::item { padding: 5px 8px; border-radius: 6px; }
#tagList::item:selected { background: rgba(255, 255, 255, 0.10); color: white; }
#tagList::item:hover:!selected { background: rgba(255, 255, 255, 0.05); }
#chip { background: rgba(255, 214, 10, 0.16); border: 1px solid rgba(255, 214, 10, 0.30); border-radius: 12px; }
#chipPartial { background: transparent; border: 1px dashed rgba(255, 214, 10, 0.45); border-radius: 12px; }
#chip QLabel, #chipPartial QLabel { color: #ffd60a; background: transparent; }
QPushButton#chipBtn { background: transparent; border: none; padding: 0 6px; min-height: 0; color: rgba(255, 214, 10, 0.75);
    font-weight: 700; }
QPushButton#chipBtn:hover { background: transparent; color: #ffffff; }
QPushButton#suggestion { background: rgba(255, 255, 255, 0.08); border: 1px solid transparent; border-radius: 12px;
    padding: 0 12px; min-height: 22px; color: rgba(255, 255, 255, 0.75); }
QPushButton#suggestion:hover { background: rgba(255, 214, 10, 0.16); color: #ffd60a; }

#mapHead { background: #1e1e1e; }
#mapHead QLabel { background: transparent; }
#mapCredit { background: rgba(255, 255, 255, 0.85); font-size: 11px; padding: 1px 6px; }
#mapNotice { background: rgba(20, 20, 22, 0.88); color: #ffffff; border-radius: 8px; padding: 6px 10px; }

#faceList { background: transparent; border: none; outline: 0; }
#faceList::item { border-radius: 12px; padding: 6px; color: rgba(255, 255, 255, 0.85); }
#faceList::item:selected { background: rgba(10, 132, 255, 0.28); }
#faceList::item:hover:!selected { background: rgba(255, 255, 255, 0.06); }
#faceList::item:focus { border: 1px solid #0a84ff; }
QPushButton#choice { text-align: left; padding: 0 16px; min-height: 38px; border-radius: 10px; font-size: 14px;
    background: rgba(255, 255, 255, 0.06); }
QPushButton#choice:hover { background: rgba(10, 132, 255, 0.22); }

#dupHead { font-size: 14px; padding: 4px 2px 8px 2px; }
#dupGroup { background: rgba(255, 255, 255, 0.05); border: 1px solid rgba(255, 255, 255, 0.06); border-radius: 12px; }
#dupGroup QLabel, #dupGroup QCheckBox { background: transparent; }
#dupGroupTitle { font-weight: 600; color: rgba(255, 255, 255, 0.55); }
#dupCard { border: 2px solid transparent; border-radius: 10px; background: rgba(255, 255, 255, 0.05); }
#dupCard[kept="true"] { border-color: #30d158; background: rgba(48, 209, 88, 0.10); }
#dupCard[kept="false"] { border-color: rgba(255, 69, 58, 0.45); }
#dupThumb { background: rgba(0, 0, 0, 0.35); border-radius: 6px; color: rgba(255, 255, 255, 0.35); }
#dupInfo { color: rgba(255, 255, 255, 0.55); font-size: 11px; }
#dupTag { color: #ffd60a; font-size: 11px; font-weight: 600; }
"""


def style_sheet(assets_dir: str) -> str:
    """Style sheet with the generated images (checkbox check mark) saved in `assets_dir`."""
    from .icons import check_image, chevron_image
    return (STYLE_TEMPLATE.replace("%CHECK%", check_image(os.path.join(assets_dir, "check.png")))
            .replace("%CHEVRON%", chevron_image(os.path.join(assets_dir, "chevron.png"))))


# without generated images (e.g. in tests): a ticked checkbox stays a solid blue square
STYLE = STYLE_TEMPLATE.replace("image: url(%CHECK%); ", "").replace(" image: url(%CHEVRON%);", "")
