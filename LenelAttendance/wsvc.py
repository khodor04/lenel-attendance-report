"""Windows service entry point for the Lenel Attendance web interface."""
import sys
import threading
import win32serviceutil
import win32service
import win32event
import servicemanager


class LenelWebService(win32serviceutil.ServiceFramework):
    _svc_name_         = 'LenelWebSvc'
    _svc_display_name_ = 'Lenel Attendance Web'
    _svc_description_  = 'Hosts the Lenel Attendance web interface on port 5000.'

    def __init__(self, args):
        win32serviceutil.ServiceFramework.__init__(self, args)
        self._stop = win32event.CreateEvent(None, 0, 0, None)

    def SvcStop(self):
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        win32event.SetEvent(self._stop)

    def SvcDoRun(self):
        servicemanager.LogMsg(
            servicemanager.EVENTLOG_INFORMATION_TYPE,
            servicemanager.PYS_SERVICE_STARTED,
            (self._svc_name_, ''),
        )
        from web.app import create_app
        from waitress import serve
        flask_app = create_app()
        threading.Thread(
            target=serve,
            args=(flask_app,),
            kwargs={'host': '0.0.0.0', 'port': 5000, 'threads': 4},
            daemon=True,
        ).start()
        win32event.WaitForSingleObject(self._stop, win32event.INFINITE)
        servicemanager.LogMsg(
            servicemanager.EVENTLOG_INFORMATION_TYPE,
            servicemanager.PYS_SERVICE_STOPPED,
            (self._svc_name_, ''),
        )


if __name__ == '__main__':
    win32serviceutil.HandleCommandLine(LenelWebService)
