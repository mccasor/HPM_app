import os

STYLE_TEMPLATE = """
* { font-size: 13px; color: #e8e8ec; }
QMainWindow, QDialog, QWidget { background: #1b1c20; }
QScrollArea, QScrollArea > QWidget > QWidget { background: #1b1c20; }
QToolTip { background: #2b2d33; color: #f0f0f3; border: 1px solid #3a3d45; padding: 4px; }

#nav { background: #141518; border: none; border-right: 1px solid #26282e; padding-top: 14px; outline: 0; }
#nav::item { padding: 11px 16px; margin: 2px 8px; border-radius: 8px; }
#nav::item:selected { background: #2a3550; color: #ffffff; }
#nav::item:hover:!selected { background: #202228; }
#nav::item:focus { border: 1px solid #6f9bff; }

QPushButton { background: #2b2d34; border: 1px solid #383b44; border-radius: 7px; padding: 6px 14px; }
QPushButton:hover { background: #343741; }
QPushButton:pressed { background: #252830; }
QPushButton:disabled { color: #777; }
QPushButton#primary { background: #3d7bfd; border-color: #3d7bfd; color: white; font-weight: 600; }
QPushButton#primary:hover { background: #5a8fff; }
QPushButton:focus, QToolButton:focus { border-color: #6f9bff; }
QPushButton#primary:focus { border-color: #b9cdff; }
QPushButton#danger { color: #ff9a9a; }
QPushButton#danger:hover { background: #5a2328; border-color: #c0444f; color: white; }
QPushButton#primary:disabled { background: #2f4470; border-color: #2f4470; color: #aab; }
QPushButton#small { padding: 3px 10px; font-size: 12px; }
QPushButton#crumb { background: transparent; border: none; padding: 4px 6px; color: #9fb8ff; font-size: 14px; }
QPushButton#crumb:hover { text-decoration: underline; }
QPushButton#crumb:disabled { color: #f0f0f3; font-weight: 600; }
#crumbSep { color: #666a75; font-size: 14px; }

QToolButton#segment { background: #24262c; border: 1px solid #383b44; padding: 6px 14px; }
QToolButton#segment:checked { background: #3d7bfd; border-color: #3d7bfd; color: white; }
QToolButton#segment:hover:!checked { background: #2e3138; }
QToolButton#segment:focus { border-color: #6f9bff; }
QToolButton#trashBtn { background: #24262c; border: 1px solid #383b44; border-radius: 6px;
    padding: 5px 9px; }
QToolButton#trashBtn:hover { background: #5a2328; border-color: #c0444f; }
QToolButton#trashBtn:focus { border-color: #6f9bff; }
QToolButton#trashBtn:disabled { background: transparent; border-color: #2c2f36; color: #555; }

QLineEdit, QComboBox, QPlainTextEdit { background: #24262c; border: 1px solid #383b44; border-radius: 6px;
    padding: 5px 8px; selection-background-color: #3d7bfd; }
QComboBox QAbstractItemView { background: #24262c; border: 1px solid #383b44; selection-background-color: #3d7bfd; }
QLineEdit:focus, QComboBox:focus { border-color: #3d7bfd; }
QGroupBox { border: 1px solid #2d3037; border-radius: 10px; margin-top: 18px; padding: 16px 14px 10px 14px;
    background: #202227; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; color: #9fb8ff; font-weight: 600; }
QGroupBox QWidget { background: transparent; }
QGroupBox QLineEdit, QGroupBox QComboBox { background: #24262c; }
QCheckBox, QRadioButton { spacing: 8px; }
QCheckBox::indicator, QRadioButton::indicator { width: 15px; height: 15px; border: 1px solid #5a5f6b;
    background: #24262c; }
QCheckBox::indicator { border-radius: 4px; }
QRadioButton::indicator { border-radius: 8px; }
QCheckBox::indicator:hover, QRadioButton::indicator:hover { border-color: #7d8fbf; }
QCheckBox:focus, QRadioButton:focus { color: #ffffff; }
QCheckBox::indicator:focus, QRadioButton::indicator:focus { border: 2px solid #6f9bff; }
QCheckBox::indicator:checked { background: #3d7bfd; border-color: #3d7bfd; image: url(%CHECK%); }
QRadioButton::indicator:checked { background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
    stop:0 white, stop:0.35 white, stop:0.45 #3d7bfd, stop:1 #3d7bfd); border-color: #3d7bfd; }
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled { background: #1e2024; border-color: #3a3d45; }

QProgressBar { background: #24262c; border: none; border-radius: 4px; height: 8px; }
QProgressBar::chunk { background: #3d7bfd; border-radius: 4px; }

QListView { background: #1b1c20; border: none; outline: 0; }
QTreeWidget { background: #17181b; border: none; border-right: 1px solid #26282e; padding: 6px; outline: 0; }
QTreeWidget::item { padding: 5px 4px; border-radius: 5px; }
QTreeWidget::item:selected { background: #2a3550; color: white; }
QTreeWidget::item:focus { border: 1px solid #6f9bff; }
QSlider::handle:horizontal:focus { background: #ffffff; border: 2px solid #6f9bff; }
QSplitter::handle { background: #26282e; width: 1px; }

QScrollBar:vertical { background: transparent; width: 11px; margin: 0; }
QScrollBar::handle:vertical { background: #3a3d46; border-radius: 5px; min-height: 30px; margin: 2px; }
QScrollBar::handle:vertical:hover { background: #4b4f5a; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QSlider::groove:horizontal { height: 4px; background: #383b44; border-radius: 2px; }
QSlider::handle:horizontal { background: #e8e8ec; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }
QSlider::sub-page:horizontal { background: #3d7bfd; border-radius: 2px; }

#datePopup { background: rgba(20, 21, 25, 225); color: white; border: 1px solid #3a3d46; border-radius: 16px;
    padding: 7px 16px; font-size: 15px; font-weight: 600; }
#rootLabel { color: #9a9eaa; }
#viewCount { color: #e8e8ec; font-weight: 600; }
#emptyHint { color: #80848f; font-size: 17px; }
#pageTitle { font-size: 22px; font-weight: 700; }
#hint { color: #9a9eaa; }
#preview { color: #c9d6ff; font-family: Consolas, Menlo, monospace; }
#warn { color: #ffb74d; }
#selectionBar { background: #22304d; border-bottom: 1px solid #2f4470; }
#selectionBar QLabel { color: #ffffff; font-weight: 600; background: transparent; }
#runBar { background: #17181b; border-top: 1px solid #26282e; }
#runBar QLabel { background: transparent; }
QToolButton#disclosure { background: transparent; border: none; color: #9fb8ff; padding: 2px 0; }
QToolButton#disclosure:hover { text-decoration: underline; }
#emptyTitle { font-size: 18px; font-weight: 600; color: #e8e8ec; }

#viewer, #viewer QWidget { background: #0c0c0e; }
#viewerBar { background: #141518; border-bottom: 1px solid #222; }
#viewerTitle { font-size: 14px; font-weight: 600; }
#viewerCounter { color: #9a9eaa; }
QPushButton#viewerNav { font-size: 24px; font-weight: 600; padding: 0 0 3px 0; }

#tagTitle { font-weight: 600; font-size: 14px; padding-bottom: 4px; }
#tagHeader { font-size: 15px; font-weight: 600; padding: 10px 14px; }
#tagSide { background: #17181b; }
#tagSide QWidget { background: transparent; }
#tagSide QLineEdit { background: #24262c; }
#tagList { background: transparent; border: none; outline: 0; }
#tagList::item { padding: 7px 8px; border-radius: 6px; }
#tagList::item:selected { background: #2a3550; color: white; }
#tagList::item:hover:!selected { background: #202228; }
#tagList::item:focus { border: 1px solid #6f9bff; }
#chip { background: #3a3220; border: 1px solid #806a2e; border-radius: 13px; }
#chipPartial { background: #26282e; border: 1px dashed #806a2e; border-radius: 13px; }
#chip QLabel, #chipPartial QLabel { color: #ffe3a3; background: transparent; }
QPushButton#chipBtn { background: transparent; border: none; padding: 0 6px; color: #d9c08a; font-weight: 700; }
QPushButton#chipBtn:hover { color: white; }
QPushButton#suggestion { background: #24262c; border: 1px solid #3d4049; border-radius: 13px; padding: 4px 12px;
    color: #cfd3dc; }
QPushButton#suggestion:hover { border-color: #806a2e; color: #ffe3a3; }

#faceList { background: transparent; border: none; outline: 0; }
#faceList::item { border-radius: 10px; padding: 6px; color: #dfe2ea; }
#faceList::item:selected { background: #2a3550; }
#faceList::item:hover:!selected { background: #22242a; }
#faceList::item:focus { border: 1px solid #6f9bff; }
QPushButton#choice { text-align: left; padding: 8px 14px; font-size: 14px; }
QPushButton#choice:hover { border-color: #3d7bfd; }

#dupHead { font-size: 14px; padding: 4px 2px 8px 2px; }
#dupGroup { background: #202227; border: 1px solid #2d3037; border-radius: 10px; }
#dupGroup QWidget { background: transparent; }
#dupGroupTitle { font-weight: 600; color: #9fb8ff; }
#dupCard { border: 2px solid #33363e; border-radius: 9px; background: #25272d; }
#dupCard[kept="true"] { border-color: #4caf50; background: #233026; }
#dupCard[kept="false"] { border-color: #5a2f30; }
#dupThumb { background: #17181b; border-radius: 6px; color: #888; }
#dupInfo { color: #b9bcc6; font-size: 11px; }
#dupTag { color: #ffd54f; font-size: 11px; font-weight: 600; }
"""


def style_sheet(assets_dir: str) -> str:
    """Foglio di stile con le immagini generate (spunta delle caselle) salvate in `assets_dir`."""
    from .icons import check_image
    return STYLE_TEMPLATE.replace("%CHECK%", check_image(os.path.join(assets_dir, "check.png")))


# senza immagini generate (es. nei test): la casella spuntata resta un quadrato blu pieno
STYLE = STYLE_TEMPLATE.replace("image: url(%CHECK%); ", "")
