@echo off
echo === RealTrans exe build (folder type, CUDA included) ===
python -m pip install --upgrade pyinstaller
if errorlevel 1 goto fail
python -m PyInstaller realtrans.spec --noconfirm --clean
if errorlevel 1 goto fail
echo.
echo DONE: dist\RealTrans\RealTrans.exe
echo Next, check it first: dist\RealTrans\RealTrans.exe --selftest
pause
exit /b 0
:fail
echo.
echo FAILED. Please copy the error messages above and send them.
pause
exit /b 1
