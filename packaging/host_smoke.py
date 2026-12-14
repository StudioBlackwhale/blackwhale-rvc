"""Exercise real branded-host spawn and Qt without loading user models/audio."""
import json
import multiprocessing
import os
from pathlib import Path
import sys


def child(queue):
    queue.put(dict(executable=sys.executable, pid=os.getpid(), calculation=sum(range(100))))


def main():
    queue = multiprocessing.get_context('spawn').Queue()
    process = multiprocessing.get_context('spawn').Process(target=child, args=(queue,))
    process.start()
    result = queue.get(timeout=30)
    process.join(30)
    assert process.exitcode == 0, process.exitcode
    assert Path(result['executable']).name == 'BlackwhaleRVC.exe', result
    assert result['calculation'] == 4950
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    from PySide6.QtGui import QFontDatabase, QIcon
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    root = Path(sys.executable).parent
    font_families = []
    for font in (root / 'rvc_ui_layout_prototype' / 'fonts').glob('*.otf'):
        index = QFontDatabase.addApplicationFont(str(font))
        assert index >= 0, str(font)
        font_families.extend(QFontDatabase.applicationFontFamilies(index))
    assert 'Pretendard' in font_families and 'Pretendard JP' in font_families, font_families
    icon = QIcon(str(root / 'rvc_ui_layout_prototype' / 'app_icon.ico'))
    assert not icon.isNull()
    import torch
    tensor = torch.tensor([2.0, 3.0], device='cuda' if torch.cuda.is_available() else 'cpu')
    assert float(tensor.sum().cpu()) == 5.0
    report = dict(executable=sys.executable, child=result, child_exitcode=process.exitcode,
                  fonts=sorted(set(font_families)), icon_sizes=[(s.width(), s.height()) for s in icon.availableSizes()],
                  torch_version=torch.__version__, cuda_available=torch.cuda.is_available(),
                  cuda_device=torch.cuda.get_device_name(0) if torch.cuda.is_available() else None)
    Path(sys.argv[1]).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    multiprocessing.freeze_support()
    main()
