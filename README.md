# StorageIQ 0.2

Open-source, cross-platform storage intelligence and duplicate finder for Windows 10/11 and Linux.

StorageIQ scans folders and drives, groups byte-identical files, detects folders with identical file manifests, visualises storage use, and offers a review-first quarantine workflow.

> **Safety design:** StorageIQ never automatically deletes files. Duplicate detection and ML-assisted prioritisation are separate from deletion. Approved files are moved to a quarantine directory and can be restored. Permanent deletion is a separate, explicit action.

## Features

- Cross-platform Python desktop GUI (PySide6).
- Interactive scan controls with live indexing/hash progress, pause/resume and cancel.
- Live CPU, available-memory and free-disk indicators; scanning yields briefly under high CPU or memory pressure.
- Optional administrator/root relaunch.
- File inventory: size, extension, timestamps, path and file type.
- Efficient duplicate detection: group by size, then compare SHA-256 hashes.
- Duplicate folder detection using relative-path + content-hash manifests.
- Similar-image detection with perceptual difference hashes.
- Similar-document detection with local text fingerprints for TXT, Markdown, HTML, RTF, CSV, DOCX, ODT and PDF files.
- Exact-content audio and video duplicate detection.
- Storage summaries by drive, extension and directory.
- Interactive, drill-down storage treemap and live free-space history.
- Largest-file listing and storage charts.
- ML recommendations trained from explicitly approved review outcomes; suggestions remain advisory.
- Quarantine, restore, and explicit permanent deletion.
- CSV export of duplicate groups.
- Scan exclusions, symlink avoidance, permission-error handling and audit log.
- SQLite scan database.

## Requirements

- Python 3.10+
- Windows 10/11 or Linux desktop
- Optional: administrator/root rights for protected locations
- Python packages: see `requirements.txt`

## Install

### Windows (PowerShell)

```powershell
py -3 -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m storageiq
```

### Ubuntu / Debian

```bash
sudo apt update
sudo apt install python3 python3-venv python3-tk
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m storageiq
```

If your Linux distribution blocks system-wide pip installs, use the virtual environment shown above.

## Packaged builds

- **Windows installer:** Install Inno Setup 6, then run `packaging\build_windows.ps1` from PowerShell. The script creates the bundled app and compiles `dist\StorageIQ-Setup.exe`.
- **Linux AppImage:** Install `appimagetool` for your architecture, then run `bash packaging/build_appimage.sh`. The script names the output for the host architecture.
- Both build paths use PyInstaller and package the installed Python dependencies. Build each artifact on its target operating system.

## Run with elevated privileges

Use **Settings → Relaunch as Administrator/Root**. StorageIQ first explains why elevated access may be useful and asks for your confirmation; your operating system may then show its own authorization prompt. You can also start the application normally; inaccessible files will be reported as skipped. Elevation is optional and should only be used when scanning trusted local storage. Do not run untrusted code as root/Administrator.

## How to use

1. Open StorageIQ.
2. Choose **Add home folder** for your personal files, **Add folder** for a specific directory, or **Add drive** to pick a mounted drive. Confirm the selected paths in the scan-locations list before starting.
3. Optionally configure excluded paths.
4. Start the scan. The inventory phase reports files found; the duplicate-hashing phase shows determinate progress.
5. Use Pause/Resume or Cancel while scanning. CPU load, available RAM and free disk space are shown on the Overview tab, and scan work yields briefly when CPU or memory pressure is high.
6. Review exact duplicate groups. Files are considered exact duplicates only when their sizes and SHA-256 hashes match.
7. For folders, StorageIQ compares relative file paths and file hashes. Folder matches are exact manifest matches, not just matching names or sizes.
8. Select the copies you want to remove. StorageIQ recommends keeping the oldest/shortest-path copy as a convenience, but **you make the final choice**.
9. Quarantine selected copies. Restore them from the Quarantine tab if needed.
10. Permanently delete only after verifying that backups and applications are unaffected.

## Similarity and ML note

- Similar-image candidates are ranked by 64-bit difference-hash distance; similar documents use 64-bit text SimHash over local document text. Default candidate threshold is 8 bits. Similarity is not proof of duplication.
- Audio/video matching uses exact SHA-256 content hashes. Transcoded or remuxed media is not considered identical.
- Only decisions explicitly approved in the ML Review tab are stored as feedback. Once there are at least two approved examples for each outcome, StorageIQ trains a local random-forest classifier for future exact-duplicate review suggestions. Until then, a deterministic keep-one baseline is shown.
- Recommendations do **not** move or delete files. Disabling ML in Settings disables classifier training; exact matching and review remain available.

## Data and privacy

- Scan metadata is stored locally in `~/.storageiq/storageiq.db` (Windows: `%USERPROFILE%\\.storageiq\\storageiq.db`).
- Quarantined files are stored under `~/.storageiq/quarantine` by default.
- File contents are read locally to compute hashes; no files are uploaded.
- The database and quarantine location can be changed in `storageiq/config.py`.

## Limitations

- Image and document fingerprints identify review candidates, not semantic equivalence. OCR is not performed; scanned PDFs and unsupported image formats may not produce fingerprints.
- Audio/video detection matches byte-identical files only; media that has been transcoded, re-encoded or remuxed will not match.
- Folder comparison excludes symlinks and inaccessible files.
- Cross-volume quarantine moves may require copying then removing the original; StorageIQ currently refuses cross-device moves rather than risk partial operations.
- Some system files are locked or protected and cannot be moved.
- A scan is a point-in-time inventory; files changed during scanning may be skipped or need a rescan.

## Development

```bash
pip install -r requirements-dev.txt
pytest
```

Contributions are welcome. Please add tests for scanner, duplicate detection, quarantine and restore behaviour.

## License

MIT. See `LICENSE`.
