import sys, csv, os, time, traceback
import sqlite3
from collections import deque
from pathlib import Path
from threading import Event

import psutil

from PySide6.QtCore import Qt, QThread, Signal, QTimer
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QLabel, QFileDialog, QTableWidget, QTableWidgetItem, QTabWidget, QMessageBox,
    QProgressBar, QLineEdit, QListWidget, QListWidgetItem, QCheckBox, QHeaderView,
    QTextEdit, QInputDialog, QComboBox
)
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle
from .db import init_db, connect
from .scanner import scan_roots
from .analyzer import (
    document_similarity_groups, duplicate_groups, folder_duplicate_groups,
    image_similarity_groups, media_duplicate_groups, largest_files,
    storage_summary, storage_tree,
)
from .actions import quarantine_file, list_quarantine, restore_item, permanently_delete
from .config import load_config, save_config
from .privileges import is_admin, relaunch_elevated
from .resources import mounted_drives, resource_snapshot
from .recommendations import recommendations, record_feedback

APP_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #f3f6fb;
    color: #233247;
    font-family: "Segoe UI", "Noto Sans", sans-serif;
    font-size: 10pt;
}
QTabWidget::pane {
    background: #ffffff;
    border: 1px solid #dce4ef;
    border-radius: 10px;
    top: -1px;
}
QTabBar::tab {
    background: #e8edf5;
    color: #52647a;
    border: 1px solid transparent;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    padding: 10px 15px;
    margin: 3px 3px 0 0;
}
QTabBar::tab:hover {
    background: #dce8f8;
    color: #174f91;
}
QTabBar::tab:selected {
    background: #ffffff;
    color: #1558a6;
    border-color: #dce4ef;
    border-bottom-color: #ffffff;
    font-weight: 600;
}
QPushButton {
    background: #ffffff;
    color: #34445a;
    border: 1px solid #cbd6e4;
    border-radius: 7px;
    padding: 8px 14px;
    min-height: 18px;
    font-weight: 600;
}
QPushButton:hover {
    background: #edf4fd;
    border-color: #7da8db;
    color: #174f91;
}
QPushButton:pressed {
    background: #dce9f8;
}
QPushButton:disabled {
    background: #edf0f5;
    color: #99a5b4;
    border-color: #dce2ea;
}
QPushButton[role="primary"] {
    background: #1769aa;
    color: #ffffff;
    border-color: #1769aa;
}
QPushButton[role="primary"]:hover {
    background: #12568f;
    border-color: #12568f;
}
QPushButton[role="primary"]:pressed {
    background: #104777;
}
QPushButton[role="success"] {
    background: #19805b;
    color: #ffffff;
    border-color: #19805b;
}
QPushButton[role="success"]:hover {
    background: #146b4b;
    border-color: #146b4b;
}
QPushButton[role="danger"] {
    background: #fff5f4;
    color: #a93232;
    border-color: #efc3c0;
}
QPushButton[role="danger"]:hover {
    background: #fde7e5;
    border-color: #d98b86;
    color: #8e2525;
}
QLabel[role="metric"] {
    background: #eaf2fc;
    color: #234f7b;
    border: 1px solid #d6e4f5;
    border-radius: 7px;
    padding: 8px 10px;
    font-weight: 600;
}
QLabel[role="summary"] {
    background: #f7f9fc;
    border: 1px solid #e1e7ef;
    border-radius: 7px;
    padding: 10px 12px;
    color: #40536b;
}
QTableWidget, QListWidget, QTextEdit, QLineEdit, QComboBox {
    background: #ffffff;
    alternate-background-color: #f7f9fc;
    color: #26364a;
    border: 1px solid #d5deea;
    border-radius: 7px;
    selection-background-color: #dcecff;
    selection-color: #153f6c;
    padding: 5px;
}
QHeaderView::section {
    background: #edf2f8;
    color: #40536b;
    border: none;
    border-bottom: 1px solid #d5deea;
    padding: 9px 8px;
    font-weight: 600;
}
QProgressBar {
    background: #e6ecf4;
    color: #ffffff;
    border: none;
    border-radius: 6px;
    min-height: 17px;
    text-align: center;
}
QProgressBar::chunk {
    background: #2879bd;
    border-radius: 6px;
}
QCheckBox {
    spacing: 8px;
}
QCheckBox::indicator {
    width: 17px;
    height: 17px;
}
QStatusBar {
    background: #eaf0f7;
    color: #53647a;
    border-top: 1px solid #d8e1eb;
}
QToolTip {
    background: #20334a;
    color: #ffffff;
    border: 1px solid #20334a;
    padding: 5px 7px;
}
"""

def _button_role(button, role):
    button.setProperty("role", role)
    button.style().unpolish(button)
    button.style().polish(button)
    return button


def fmt(n):
    n = float(n)
    for unit in ("B","KB","MB","GB","TB"):
        if n < 1024 or unit == "TB": return f"{n:.1f} {unit}"
        n /= 1024

class ScanWorker(QThread):
    progress = Signal(int, int, str)
    stage_progress = Signal(str, int, int, str)
    done = Signal(dict)
    failed = Signal(str)
    def __init__(self, roots):
        super().__init__()
        self.roots = roots
        self.cancel_event = Event()
        self.pause_event = Event()
    def run(self):
        try:
            last_progress = 0.0
            def emit_progress(files, byte_count, path):
                nonlocal last_progress
                now = time.monotonic()
                if now - last_progress >= 0.1:
                    self.progress.emit(files, byte_count, path)
                    last_progress = now

            result = scan_roots(self.roots,
                progress=emit_progress,
                cancelled=self.cancel_event,
                paused=self.pause_event,
                stage_progress=self.stage_progress.emit)
            self.done.emit(result)
        except Exception:
            self.failed.emit(traceback.format_exc())

class Chart(FigureCanvasQTAgg):
    def __init__(self):
        self.fig = Figure(figsize=(7,4), tight_layout=True, facecolor="#ffffff")
        super().__init__(self.fig)

class TreemapChart(Chart):
    node_activated = Signal(object)

    def __init__(self):
        super().__init__()
        self.nodes = []
        self.mpl_connect("button_press_event", self._activate_node)

    def draw_tree(self, node):
        self.fig.clear()
        self.nodes = []
        ax = self.fig.add_subplot(111)
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)
        ax.set_axis_off()
        palette = ("#4e79a7", "#59a14f", "#f28e2b", "#af7aa1", "#76b7b2", "#e15759")

        def draw_children(parent, x, y, width, height, depth):
            children = parent.get("children", [])
            if len(children) > 250:
                children = children[:249] + [{
                    "name": f"Other {len(children) - 249} items",
                    "path": None,
                    "size": sum(child["size"] for child in children[249:]),
                    "children": [],
                }]
            total = sum(child["size"] for child in children)
            if not children or total <= 0:
                return
            horizontal = width >= height
            offset = 0.0
            for index, child in enumerate(children):
                share = child["size"] / total
                if horizontal:
                    child_width = width * share
                    rect = (x + offset, y, child_width, height)
                    offset += child_width
                else:
                    child_height = height * share
                    rect = (x, y + offset, width, child_height)
                    offset += child_height
                patch = Rectangle(
                    (rect[0], rect[1]), rect[2], rect[3],
                    facecolor=palette[depth % len(palette)],
                    edgecolor="white", linewidth=1,
                )
                ax.add_patch(patch)
                self.nodes.append((patch, child))
                if rect[2] > 0.07 and rect[3] > 0.07:
                    ax.text(
                        rect[0] + 0.01, rect[1] + rect[3] - 0.025,
                        child["name"][:32], color="white", fontsize=8,
                        va="top", clip_on=True,
                    )

        draw_children(node, 0, 0, 1, 1, 0)
        self.draw()

    def _activate_node(self, event):
        if event.inaxes is None or event.xdata is None or event.ydata is None:
            return
        for patch, node in reversed(self.nodes):
            if node.get("children") and patch.contains_point(
                (event.x, event.y), radius=0
            ):
                self.node_activated.emit(node["path"])
                return

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("StorageIQ 0.2 — Intelligent Storage Manager")
        self.resize(1200, 780)
        self.setStyleSheet(APP_STYLESHEET)
        self.current_scan = None
        self.roots = []
        self.worker = None
        self.monitor_history = deque(maxlen=120)
        self.last_monitor_chart_update = 0.0
        self.treemap_root = None
        self.treemap_selected = None
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self._build_dashboard()
        self._build_treemap()
        self._build_monitor()
        self._build_duplicates()
        self._build_folders()
        self._build_large()
        self._build_images()
        self._build_documents()
        self._build_media()
        self._build_ml()
        self._build_quarantine()
        self._build_settings()
        self.statusBar().showMessage("Ready")
        self.resource_timer = QTimer(self)
        self.resource_timer.setInterval(1000)
        self.resource_timer.timeout.connect(self.refresh_resources)
        self.resource_timer.start()
        self.refresh_resources()
        self.refresh_quarantine()

    def _build_dashboard(self):
        w=QWidget(); l=QVBoxLayout(w)
        top=QHBoxLayout()
        self.root_label=QLabel("No scan locations selected")
        add=QPushButton("Add folder"); add.clicked.connect(self.add_root)
        add_drive=QPushButton("Add drive"); add_drive.setToolTip("Choose a mounted drive as a scan location")
        add_drive.clicked.connect(self.add_drive)
        add_home=QPushButton("Add home folder"); add_home.setToolTip("Add your personal user folder as a scan location")
        add_home.clicked.connect(self.add_home_folder)
        remove=QPushButton("Remove selected"); remove.clicked.connect(self.remove_root)
        self.start_btn=_button_role(QPushButton("Start scan"),"primary"); self.start_btn.clicked.connect(self.start_scan)
        self.pause_btn=QPushButton("Pause"); self.pause_btn.clicked.connect(self.toggle_pause); self.pause_btn.setEnabled(False)
        self.stop_btn=_button_role(QPushButton("Cancel scan"),"danger"); self.stop_btn.clicked.connect(self.cancel_scan); self.stop_btn.setEnabled(False)
        top.addWidget(add); top.addWidget(add_drive); top.addWidget(add_home); top.addWidget(remove)
        top.addWidget(self.start_btn); top.addWidget(self.pause_btn); top.addWidget(self.stop_btn)
        l.addLayout(top); l.addWidget(self.root_label)
        self.roots_list=QListWidget(); l.addWidget(self.roots_list)
        self.progress=QProgressBar(); self.progress.setRange(0,0); self.progress.setTextVisible(True); self.progress.hide(); l.addWidget(self.progress)
        self.scan_detail=QLabel("Select folders or drives, then start a scan.")
        l.addWidget(self.scan_detail)
        resources=QHBoxLayout()
        self.cpu_resource=QLabel("CPU: measuring…")
        self.memory_resource=QLabel("Memory: measuring…")
        self.disk_resource=QLabel("Free disk: measuring…")
        for label in (self.cpu_resource,self.memory_resource,self.disk_resource):
            label.setProperty("role", "metric")
            label.style().unpolish(label)
            label.style().polish(label)
            label.setMinimumWidth(170)
            resources.addWidget(label)
        l.addLayout(resources)
        self.stats=QLabel("Select folders or drives, then start a scan.")
        self.stats.setProperty("role", "summary")
        self.stats.style().unpolish(self.stats)
        self.stats.style().polish(self.stats)
        l.addWidget(self.stats)
        self.chart=Chart(); l.addWidget(self.chart)
        self.tabs.addTab(w,"Overview")

    def _build_treemap(self):
        w=QWidget(); l=QVBoxLayout(w)
        controls=QHBoxLayout()
        self.treemap_up_btn=_button_role(QPushButton("Up"),"secondary")
        self.treemap_up_btn.setEnabled(False)
        self.treemap_up_btn.clicked.connect(self.treemap_up)
        self.treemap_label=QLabel("Run a scan to explore storage use by folder.")
        controls.addWidget(self.treemap_up_btn)
        controls.addWidget(self.treemap_label,1)
        l.addLayout(controls)
        self.treemap=TreemapChart()
        self.treemap.node_activated.connect(self.open_treemap_folder)
        l.addWidget(self.treemap)
        l.addWidget(QLabel("Rectangle area represents indexed file size. Click a folder to drill down."))
        self.tabs.addTab(w,"Storage Map")

    def _build_monitor(self):
        w=QWidget(); l=QVBoxLayout(w)
        self.monitor_status=QLabel("Monitoring available storage on the selected scan locations.")
        l.addWidget(self.monitor_status)
        self.monitor_chart=Chart()
        l.addWidget(self.monitor_chart)
        l.addWidget(QLabel("Live free-space history · last two minutes · samples every second"))
        self.tabs.addTab(w,"Storage Monitor")

    def add_root(self):
        p=QFileDialog.getExistingDirectory(self,"Select folder or drive")
        self._add_root(p)
    def add_home_folder(self):
        self._add_root(str(Path.home()))
    def add_drive(self):
        try:
            drives=mounted_drives()
        except (OSError, psutil.Error) as exc:
            QMessageBox.warning(self,"Drive list unavailable",f"Could not list mounted drives: {exc}")
            return
        if not drives:
            QMessageBox.information(self,"No mounted drives","No mounted drives were found. You can still add a folder.")
            return
        choices=[]
        choices_to_drives={}
        for part,mountpoint in drives:
            details=f"{mountpoint} — {part.device} ({part.fstype or 'unknown filesystem'})"
            while details in choices:
                details += " *"
            choices.append(details)
            choices_to_drives[details]=mountpoint
        selected,accepted=QInputDialog.getItem(
            self,"Select drive","Choose the mounted drive to scan:",choices,0,False
        )
        if accepted and selected in choices_to_drives:
            self._add_root(choices_to_drives[selected])
    def _add_root(self,path):
        if not path:
            return
        normalized=os.path.abspath(os.path.normpath(os.path.expanduser(path)))
        keys={os.path.normcase(os.path.normpath(os.path.abspath(root))) for root in self.roots}
        if os.path.normcase(normalized) not in keys:
            self.roots.append(normalized)
            self.roots_list.addItem(normalized)
            self.root_label.setText(f"{len(self.roots)} location(s) selected")
    def remove_root(self):
        row=self.roots_list.currentRow()
        if row>=0:
            self.roots.pop(row); self.roots_list.takeItem(row); self.root_label.setText(f"{len(self.roots)} location(s) selected")
    def start_scan(self):
        if not self.roots:
            QMessageBox.information(self,"Select locations","Add at least one folder or drive first."); return
        self.start_btn.setEnabled(False); self.stop_btn.setEnabled(True); self.progress.show()
        self.pause_btn.setEnabled(True); self.pause_btn.setText("Pause")
        self.progress.setRange(0,0); self.progress.setFormat("Indexing files…")
        self.scan_detail.setText("Preparing scan")
        self.worker=ScanWorker(self.roots)
        self.worker.progress.connect(self.scan_progress)
        self.worker.stage_progress.connect(self.scan_stage_progress)
        self.worker.done.connect(self.scan_done); self.worker.failed.connect(self.scan_failed); self.worker.start()
    def scan_progress(self,n,b,p):
        self.scan_detail.setText(f"Indexing · {n:,} files · {fmt(b)} read · {p[-100:]}")
        self.statusBar().showMessage(f"Indexing {n:,} files · {fmt(b)}")
    def scan_stage_progress(self,stage,current,total,detail):
        if stage == "inventory":
            self.progress.setRange(0,0)
            self.progress.setFormat(f"Indexing · {current:,} files")
            self.scan_detail.setText("Indexing files and recording their sizes")
        elif stage == "hashing":
            self.progress.setRange(0,max(total,1))
            self.progress.setValue(min(current,total))
            self.progress.setFormat(f"Hashing duplicate candidates · {current:,}/{total:,}")
            self.scan_detail.setText(f"Hashing · {detail[-100:]}" if detail else "Preparing duplicate hash pass")
        elif stage == "similarity":
            self.progress.setRange(0,max(total,1))
            self.progress.setValue(min(current,total))
            self.progress.setFormat(f"Creating similarity fingerprints · {current:,}/{total:,}")
            self.scan_detail.setText(
                f"Similarity analysis · {detail[-100:]}" if detail else
                "Preparing image and document fingerprints"
            )
        elif stage == "complete":
            self.progress.setRange(1,1); self.progress.setValue(1)
            self.progress.setFormat("Scan complete")
        elif stage == "cancelled":
            self.progress.setFormat("Scan cancelled")
        if detail == "Paused":
            self.scan_detail.setText("Paused · waiting for you to resume")
    def toggle_pause(self):
        if not self.worker or not self.worker.isRunning():
            return
        if self.worker.pause_event.is_set():
            self.worker.pause_event.clear()
            self.pause_btn.setText("Pause")
            self.statusBar().showMessage("Scan resumed")
        else:
            self.worker.pause_event.set()
            self.pause_btn.setText("Resume")
            self.statusBar().showMessage("Pausing scan…")
    def cancel_scan(self):
        if self.worker:
            self.worker.cancel_event.set()
            self.pause_btn.setEnabled(False)
            self.stop_btn.setEnabled(False)
            self.scan_detail.setText("Cancelling scan…")
            self.statusBar().showMessage("Cancellation requested…")
    def scan_done(self,result):
        self.current_scan=result["scan_id"]; self.start_btn.setEnabled(True); self.stop_btn.setEnabled(False); self.pause_btn.setEnabled(False)
        self.stats.setText(f"Scan #{self.current_scan}: {result['files_seen']:,} files · {fmt(result['bytes_seen'])} indexed · {result['errors']} errors · {result['hashed_candidates']} same-size files hashed")
        self.refresh_all()
        message = "Scan cancelled" if result["cancelled"] else "Scan completed"
        self.scan_detail.setText(message)
        self.statusBar().showMessage(message)
    def scan_failed(self,msg):
        self.progress.hide(); self.start_btn.setEnabled(True); self.stop_btn.setEnabled(False); self.pause_btn.setEnabled(False)
        QMessageBox.critical(self,"Scan failed",msg)
    def refresh_resources(self):
        try:
            snapshot=resource_snapshot(self.roots)
        except (OSError, psutil.Error) as exc:
            self.cpu_resource.setText("CPU: unavailable")
            self.memory_resource.setText("Memory: unavailable")
            self.disk_resource.setText("Disk: unavailable")
            self.statusBar().showMessage(f"Device resource monitor unavailable: {exc}")
            return
        self.cpu_resource.setText(f"CPU load: {snapshot['cpu_percent']:.0f}%")
        self.memory_resource.setText(
            f"RAM available: {fmt(snapshot['memory_available'])} / {fmt(snapshot['memory_total'])}"
        )
        self.cpu_resource.setStyleSheet(
            "color: #b45309;" if snapshot["cpu_percent"] >= 90 else ""
        )
        memory_pressure = snapshot["memory_available"] < 512 * 1024**2
        self.memory_resource.setStyleSheet("color: #b45309;" if memory_pressure else "")
        if snapshot["disk_free"] is None:
            self.disk_resource.setText("Free disk: unavailable")
        else:
            self.disk_resource.setText(f"Free disk: {fmt(snapshot['disk_free'])}")
            self.disk_resource.setStyleSheet(
                "color: #b45309;" if snapshot["disk_free"] < 1024**3 else ""
            )
            now = time.monotonic()
            self.monitor_history.append((now, snapshot["disk_free"]))
            if snapshot["disk_free"] < 1024**3:
                self.monitor_status.setText(
                    f"Low free space warning · {fmt(snapshot['disk_free'])} remains "
                    "on the tightest monitored disk."
                )
                self.monitor_status.setStyleSheet("color: #b45309;")
            else:
                self.monitor_status.setText(
                    f"Monitoring free space · {fmt(snapshot['disk_free'])} available "
                    "on the tightest monitored disk."
                )
                self.monitor_status.setStyleSheet("")
            if now - self.last_monitor_chart_update >= 5:
                self.refresh_monitor_chart()
                self.last_monitor_chart_update = now
        if self.worker and self.worker.isRunning() and (
            snapshot["cpu_percent"] >= 90 or memory_pressure
        ) and not self.worker.pause_event.is_set():
            self.scan_detail.setText("High system load · scan is reducing its resource usage")

    def refresh_monitor_chart(self):
        self.monitor_chart.fig.clear()
        ax=self.monitor_chart.fig.add_subplot(111)
        if self.monitor_history:
            now=self.monitor_history[-1][0]
            minutes=[(sample[0]-now)/60 for sample in self.monitor_history]
            free=[sample[1]/1024**3 for sample in self.monitor_history]
            ax.plot(minutes,free,color="#4e79a7",linewidth=2)
            ax.set_xlabel("Minutes")
            ax.set_ylabel("Free space (GB)")
            ax.set_xlim(min(minutes) if min(minutes) < 0 else -1,0)
            ax.grid(True,alpha=.25)
        else:
            ax.text(.5,.5,"Waiting for disk samples",ha="center",va="center")
        ax.set_title("Available disk space")
        self.monitor_chart.draw()

    def _find_treemap_node(self, node, path):
        if node.get("path") == path:
            return node
        for child in node.get("children", []):
            found=self._find_treemap_node(child,path)
            if found:
                return found
        return None

    def refresh_treemap(self):
        if not self.current_scan:
            return
        self.treemap_root=storage_tree(self.current_scan)
        if not self.treemap_root["children"]:
            self.treemap_selected=None
        node=(self._find_treemap_node(self.treemap_root,self.treemap_selected)
              if self.treemap_selected else self.treemap_root)
        if node is None:
            self.treemap_selected=None
            node=self.treemap_root
        self.treemap.draw_tree(node)
        self.treemap_up_btn.setEnabled(bool(self.treemap_selected))
        title=node["name"] or str(node["path"])
        self.treemap_label.setText(f"{title} · {fmt(node['size'])}")

    def open_treemap_folder(self, path):
        self.treemap_selected=path
        self.refresh_treemap()

    def treemap_up(self):
        if not self.treemap_selected or not self.treemap_root:
            return
        node=self._find_treemap_node(self.treemap_root,self.treemap_selected)
        parent_path=Path(self.treemap_selected).parent
        parent=self._find_treemap_node(self.treemap_root,str(parent_path))
        if node is not None and parent is not None and parent is not self.treemap_root:
            self.treemap_selected=parent["path"]
        else:
            self.treemap_selected=None
        self.refresh_treemap()
    def _require_scan(self):
        if not self.current_scan:
            QMessageBox.information(self,"No scan","Run a scan first."); return False
        return True
    def refresh_all(self):
        self.refresh_duplicates(); self.refresh_folders(); self.refresh_large()
        self.refresh_images(); self.refresh_documents(); self.refresh_media()
        self.refresh_ml(); self.refresh_chart(); self.refresh_treemap()

    def _build_duplicates(self):
        w=QWidget(); l=QVBoxLayout(w)
        l.addWidget(QLabel("Exact duplicates: same file size and identical SHA-256 content hash. Select files to quarantine."))
        self.dupe_table=QTableWidget(0,4); self.dupe_table.setHorizontalHeaderLabels(["Keep? / Action","Path","Size","SHA-256"])
        self.dupe_table.horizontalHeader().setSectionResizeMode(1,QHeaderView.Stretch); l.addWidget(self.dupe_table)
        row=QHBoxLayout(); b=_button_role(QPushButton("Quarantine selected rows"),"danger"); b.clicked.connect(self.quarantine_selected); e=QPushButton("Export CSV"); e.clicked.connect(self.export_duplicates)
        row.addWidget(b); row.addWidget(e); l.addLayout(row)
        self.tabs.addTab(w,"Duplicate Files")
    def refresh_duplicates(self):
        if not self.current_scan:return
        groups=duplicate_groups(self.current_scan); self.dupe_table.setRowCount(0)
        for group in groups:
            ranked=sorted(group, key=lambda item: (item["mtime"], len(item["path"]), item["path"]))
            keep_path=ranked[0]["path"]
            for item in group:
                r=self.dupe_table.rowCount(); self.dupe_table.insertRow(r)
                cb=QTableWidgetItem("KEEP (suggested)" if item["path"] == keep_path else "Review / select")
                cb.setFlags(cb.flags() | Qt.ItemIsUserCheckable); cb.setCheckState(Qt.Unchecked)
                cb.setData(Qt.UserRole,item["path"]); self.dupe_table.setItem(r,0,cb)
                self.dupe_table.setItem(r,1,QTableWidgetItem(item["path"]))
                self.dupe_table.setItem(r,2,QTableWidgetItem(fmt(item["size"])))
                self.dupe_table.setItem(r,3,QTableWidgetItem(item["sha256"][:18]+"…"))
    def quarantine_selected(self):
        paths=[]
        for r in range(self.dupe_table.rowCount()):
            item=self.dupe_table.item(r,0)
            if item and item.checkState()==Qt.Checked: paths.append(item.data(Qt.UserRole))
        if not paths:return
        answer=QMessageBox.warning(self,"Confirm quarantine",
            f"Move {len(paths)} selected file(s) into quarantine? This is reversible, but verify the selected paths.",
            QMessageBox.Yes|QMessageBox.Cancel)
        if answer!=QMessageBox.Yes:return
        errors=[]
        for p in paths:
            try: quarantine_file(p)
            except Exception as e: errors.append(f"{p}: {e}")
        QMessageBox.information(self,"Quarantine",f"Moved {len(paths)-len(errors)} file(s)."+("\n\nErrors:\n"+"\n".join(errors[:10]) if errors else ""))
        self.refresh_quarantine()
    def export_duplicates(self):
        if not self._require_scan():return
        p,_=QFileDialog.getSaveFileName(self,"Export duplicate report","storageiq-duplicates.csv","CSV (*.csv)")
        if not p:return
        with open(p,"w",newline="",encoding="utf-8") as f:
            wr=csv.writer(f); wr.writerow(["path","size_bytes","sha256"])
            for g in duplicate_groups(self.current_scan):
                for x in g:wr.writerow([x["path"],x["size"],x["sha256"]])
        QMessageBox.information(self,"Exported",p)

    def _build_folders(self):
        w=QWidget(); l=QVBoxLayout(w)
        l.addWidget(QLabel("Folder groups have identical relative filenames and matching file hashes. Only fully hashed files are considered."))
        self.folder_list=QListWidget(); l.addWidget(self.folder_list)
        b=_button_role(QPushButton("Refresh folder comparison"),"secondary"); b.clicked.connect(self.refresh_folders); l.addWidget(b)
        self.tabs.addTab(w,"Duplicate Folders")
    def refresh_folders(self):
        self.folder_list.clear()
        if not self.current_scan:return
        for group in folder_duplicate_groups(self.current_scan):
            self.folder_list.addItem("MATCHING FOLDER SET")
            for p in group:self.folder_list.addItem("   "+p)

    def _build_large(self):
        w=QWidget(); l=QVBoxLayout(w); self.large_table=QTableWidget(0,3)
        self.large_table.setHorizontalHeaderLabels(["Path","Size","Type"]); self.large_table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        l.addWidget(self.large_table); self.tabs.addTab(w,"Largest Files")
    def refresh_large(self):
        if not self.current_scan:return
        rows=largest_files(self.current_scan); self.large_table.setRowCount(0)
        for x in rows:
            r=self.large_table.rowCount();self.large_table.insertRow(r)
            for c,v in enumerate([x["path"],fmt(x["size"]),x["extension"]]):self.large_table.setItem(r,c,QTableWidgetItem(str(v)))

    def _build_similarity_tab(self, title, description, table_attribute, refresh):
        w=QWidget(); l=QVBoxLayout(w)
        l.addWidget(QLabel(description))
        table=QTableWidget(0,5)
        table.setHorizontalHeaderLabels(["Review / Action","Group","Match detail","Path","Size"])
        table.horizontalHeader().setSectionResizeMode(3,QHeaderView.Stretch)
        setattr(self,table_attribute,table)
        l.addWidget(table)
        row=QHBoxLayout()
        refresh_btn=_button_role(QPushButton("Refresh matches"),"secondary")
        refresh_btn.clicked.connect(refresh)
        quarantine_btn=_button_role(QPushButton("Quarantine selected rows"),"danger")
        quarantine_btn.clicked.connect(
            lambda checked=False, selected_table=table:
                self.quarantine_similarity_selected(selected_table)
        )
        row.addWidget(refresh_btn);row.addWidget(quarantine_btn);l.addLayout(row)
        self.tabs.addTab(w,title)

    def _build_images(self):
        self._build_similarity_tab(
            "Similar Images",
            "Perceptual difference-hash matches (Hamming distance ≤ 8 of 64 bits). "
            "Review images before taking action; near matches are not proof of duplication.",
            "image_table",self.refresh_images,
        )

    def _build_documents(self):
        self._build_similarity_tab(
            "Similar Documents",
            "Text-content SimHash matches (Hamming distance ≤ 8 of 64 bits). "
            "Text is processed locally and only fingerprints are saved.",
            "document_table",self.refresh_documents,
        )

    def _build_media(self):
        self._build_similarity_tab(
            "Audio & Video",
            "Exact SHA-256 matches for audio and video files. Transcoded or remuxed "
            "media is not treated as identical.",
            "media_table",self.refresh_media,
        )

    def _populate_similarity_table(self, table, groups, detail):
        table.setRowCount(0)
        for group_number, group in enumerate(groups,1):
            for item in group:
                row=table.rowCount();table.insertRow(row)
                action=QTableWidgetItem("Review / select")
                action.setFlags(action.flags() | Qt.ItemIsUserCheckable)
                action.setCheckState(Qt.Unchecked)
                action.setData(Qt.UserRole,item["path"])
                table.setItem(row,0,action)
                table.setItem(row,1,QTableWidgetItem(str(group_number)))
                table.setItem(row,2,QTableWidgetItem(detail(item)))
                table.setItem(row,3,QTableWidgetItem(item["path"]))
                table.setItem(row,4,QTableWidgetItem(fmt(item["size"])))

    def refresh_images(self):
        if self.current_scan:
            groups=image_similarity_groups(self.current_scan)
            self._populate_similarity_table(
                self.image_table,groups,
                lambda item:f"Hamming distance {item['hamming_distance']} / 64",
            )

    def refresh_documents(self):
        if self.current_scan:
            groups=document_similarity_groups(self.current_scan)
            self._populate_similarity_table(
                self.document_table,groups,
                lambda item:f"Hamming distance {item['hamming_distance']} / 64",
            )

    def refresh_media(self):
        if self.current_scan:
            groups=media_duplicate_groups(self.current_scan)
            self._populate_similarity_table(
                self.media_table,groups,
                lambda item:f"{item['media_type']} · exact SHA-256",
            )

    def quarantine_similarity_selected(self, table):
        paths=[
            table.item(row,0).data(Qt.UserRole)
            for row in range(table.rowCount())
            if table.item(row,0) and table.item(row,0).checkState()==Qt.Checked
        ]
        if not paths:
            return
        answer=QMessageBox.warning(
            self,"Confirm quarantine",
            f"Move {len(paths)} selected file(s) into quarantine? Similarity matches "
            "can include legitimate variations; confirm each selected path.",
            QMessageBox.Yes|QMessageBox.Cancel,
        )
        if answer!=QMessageBox.Yes:
            return
        errors=[]
        for path in paths:
            try:
                quarantine_file(path)
            except (OSError, ValueError, sqlite3.Error) as exc:
                errors.append(f"{path}: {exc}")
        moved=len(paths)-len(errors)
        QMessageBox.information(
            self,"Quarantine",
            f"Moved {moved} file(s)."+(
                "\n\nErrors:\n"+"\n".join(errors[:10]) if errors else ""
            ),
        )
        self.refresh_quarantine()

    def _build_ml(self):
        w=QWidget(); l=QVBoxLayout(w)
        l.addWidget(QLabel(
            "Recommendations apply only to exact duplicate groups. Approved review "
            "decisions are stored locally and train future recommendations; suggestions "
            "remain advisory and never move or delete files."
        ))
        self.ml_table=QTableWidget(0,5)
        self.ml_table.setHorizontalHeaderLabels(
            ["Suggested action","Path","Size","Confidence","Approve as"]
        )
        self.ml_table.horizontalHeader().setSectionResizeMode(1,QHeaderView.Stretch)
        l.addWidget(self.ml_table)
        row=QHBoxLayout()
        approve=_button_role(QPushButton("Approve decision for selected row"),"primary")
        approve.clicked.connect(self.approve_ml_decision)
        refresh=_button_role(QPushButton("Refresh recommendations"),"secondary")
        refresh.clicked.connect(self.refresh_ml)
        row.addWidget(approve);row.addWidget(refresh);l.addLayout(row)
        self.tabs.addTab(w,"ML Review")
    def refresh_ml(self):
        self.ml_table.setRowCount(0)
        if not self.current_scan:return
        for x in recommendations(self.current_scan):
            r=self.ml_table.rowCount();self.ml_table.insertRow(r)
            action="Keep" if x["recommendation"]=="keep" else "Quarantine"
            self.ml_table.setItem(r,0,QTableWidgetItem(f"{action} · {x['model_source']}"))
            path_item=QTableWidgetItem(x["path"])
            path_item.setData(Qt.UserRole,x)
            self.ml_table.setItem(r,1,path_item)
            self.ml_table.setItem(r,2,QTableWidgetItem(fmt(x["size"])))
            confidence="—" if not x["confidence"] else f"{x['confidence']:.0%}"
            self.ml_table.setItem(r,3,QTableWidgetItem(confidence))
            choice=QComboBox()
            choice.addItem("Keep","keep")
            choice.addItem("Quarantine","quarantine")
            choice.setCurrentIndex(0 if x["recommendation"]=="keep" else 1)
            self.ml_table.setCellWidget(r,4,choice)

    def approve_ml_decision(self):
        row=self.ml_table.currentRow()
        if row<0:
            return
        item=self.ml_table.item(row,1).data(Qt.UserRole)
        choice=self.ml_table.cellWidget(row,4)
        try:
            record_feedback(item,choice.currentData())
        except (sqlite3.Error, ValueError, KeyError) as exc:
            QMessageBox.critical(self,"Decision not saved",str(exc))
            return
        QMessageBox.information(
            self,"Decision approved",
            "This review outcome was saved locally and will inform later recommendations.",
        )
        self.refresh_ml()

    def _build_quarantine(self):
        w=QWidget(); l=QVBoxLayout(w)
        self.q_table=QTableWidget(0,4);self.q_table.setHorizontalHeaderLabels(["ID","Original path","Size","Quarantine path"])
        self.q_table.horizontalHeader().setSectionResizeMode(1,QHeaderView.Stretch);self.q_table.horizontalHeader().setSectionResizeMode(3,QHeaderView.Stretch);l.addWidget(self.q_table)
        row=QHBoxLayout();b=_button_role(QPushButton("Restore selected"),"success");b.clicked.connect(self.restore_selected)
        d=_button_role(QPushButton("Permanently delete selected"),"danger");d.clicked.connect(self.delete_selected)
        row.addWidget(b);row.addWidget(d);l.addLayout(row);self.tabs.addTab(w,"Quarantine")
    def refresh_quarantine(self):
        self.q_table.setRowCount(0)
        for x in list_quarantine():
            r=self.q_table.rowCount();self.q_table.insertRow(r)
            vals=[x["id"],x["original_path"],fmt(x["size"]),x["quarantine_path"]]
            for c,v in enumerate(vals):
                it=QTableWidgetItem(str(v));it.setData(Qt.UserRole,x["id"]);self.q_table.setItem(r,c,it)
    def _selected_qid(self):
        r=self.q_table.currentRow()
        return self.q_table.item(r,0).data(Qt.UserRole) if r>=0 else None
    def restore_selected(self):
        qid=self._selected_qid()
        if qid is None:return
        try:restore_item(qid);self.refresh_quarantine();QMessageBox.information(self,"Restored","File restored to its original location.")
        except Exception as e:QMessageBox.critical(self,"Restore failed",str(e))
    def delete_selected(self):
        qid=self._selected_qid()
        if qid is None:return
        if QMessageBox.critical(self,"Permanent deletion","Permanently delete this quarantined file? This cannot be undone.",
                                QMessageBox.Yes|QMessageBox.Cancel)!=QMessageBox.Yes:return
        try:permanently_delete(qid);self.refresh_quarantine()
        except Exception as e:QMessageBox.critical(self,"Delete failed",str(e))

    def _build_settings(self):
        w=QWidget();l=QVBoxLayout(w);cfg=load_config()
        self.ml_check=QCheckBox(
            "Enable trained recommendations from approved decisions (scikit-learn)"
        )
        self.ml_check.setChecked(cfg.get("use_ml",True));l.addWidget(self.ml_check)
        l.addWidget(QLabel("Excluded paths (one per line; these paths are skipped during future scans):"))
        self.exclude=QTextEdit(); self.exclude.setPlainText("\n".join(cfg.get("exclude_paths",[])));l.addWidget(self.exclude)
        save=_button_role(QPushButton("Save settings"),"primary");save.clicked.connect(self.save_settings);l.addWidget(save)
        admin=QPushButton("Relaunch as Administrator / Root");admin.clicked.connect(self.elevate);l.addWidget(admin)
        self.admin_label=QLabel("Elevated privileges: "+("Yes" if is_admin() else "No — inaccessible paths may be skipped"));l.addWidget(self.admin_label)
        l.addStretch();self.tabs.addTab(w,"Settings")
    def save_settings(self):
        cfg=load_config();cfg["use_ml"]=self.ml_check.isChecked();cfg["exclude_paths"]=[x.strip() for x in self.exclude.toPlainText().splitlines() if x.strip()]
        save_config(cfg);QMessageBox.information(self,"Settings","Settings saved. Exclusions apply to future scans.")
    def elevate(self):
        if is_admin():QMessageBox.information(self,"Privileges","Already running with elevated privileges.");return
        answer=QMessageBox.warning(
            self,
            "Confirm elevated access",
            "StorageIQ is requesting administrator/root access so it can scan protected locations. "
            "Elevated access can expose system files and gives this application broader control of "
            "your device. Continue only if you trust this application. Your operating system may "
            "show a separate authorization prompt.",
            QMessageBox.Yes|QMessageBox.Cancel,
            QMessageBox.Cancel,
        )
        if answer!=QMessageBox.Yes:return
        if relaunch_elevated():QApplication.quit()
        else:QMessageBox.warning(self,"Elevation unavailable","Could not request elevation. On Linux install/configure pkexec, or start the app with sudo. On Windows approve the UAC prompt.")

    def refresh_chart(self):
        if not self.current_scan:return
        summary=storage_summary(self.current_scan); self.chart.fig.clear()
        ax=self.chart.fig.add_subplot(111)
        data=sorted(summary["by_extension"].items(),key=lambda x:x[1],reverse=True)[:10]
        if data:
            labels=[x[0] for x in data]; sizes=[x[1] for x in data]
            ax.pie(sizes,labels=labels,autopct=lambda p:f"{p:.1f}%" if p>=4 else "",startangle=90)
            ax.set_title(f"Storage by file type · {fmt(summary['total_bytes'])} indexed")
        else:ax.text(.5,.5,"No storage data",ha="center",va="center")
        self.chart.draw()

def main():
    init_db()
    app=QApplication(sys.argv)
    win=MainWindow();win.show()
    sys.exit(app.exec())
