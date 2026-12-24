@echo off
rem Joins the downloaded parts into ZorvakOS.iso and checks the result.
cd /d "%~dp0"
copy /b @PARTS@ ZorvakOS.iso
if errorlevel 1 goto failed
certutil -hashfile ZorvakOS.iso SHA256 | findstr /i "@SUM@" >nul
if errorlevel 1 goto failed
echo.
echo ZorvakOS.iso is ready. You can delete the parts.
pause
exit /b 0

:failed
echo.
echo This did not work. A part may be missing or damaged; download the parts again.
pause
exit /b 1
