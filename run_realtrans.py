"""exe 묶음용 시작 파일 (PyInstaller가 이 파일을 진입점으로 씀)."""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from realtrans.app import main
    sys.exit(main())
