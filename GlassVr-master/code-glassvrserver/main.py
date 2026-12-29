#main: creates the window and starts everything

import importlib

import ctypes
try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("GlassVR.App")
except Exception:
    pass

def execute(script_name, func_name, args):
    script = importlib.import_module(script_name)
    function = getattr(script, func_name)
    function(*args)

if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()

    import sys
    import time

    from settings import Settings_Pipe
    import sender as sd
    import threading

    from sender import _run_devices

    shutdown = multiprocessing.Event()
    ui = None
    req_q = multiprocessing.Queue()
    res_q = multiprocessing.Queue()

    def heartbeat():
        global ui
        count = 0
        count2 = 0

        while(True):
            if shutdown.wait(timeout=1):
                print("shutting down normally")
                req_q.put(("STOP", ()))
                for thread in threading.enumerate():
                    print(f"{thread.name}, is daemon: {thread.daemon}, id: {thread.ident}")
                sys.exit()
            else:
                if ui is None or not ui.is_alive():
                    count = count + 1
                    count2 = 0
                    if count == 3:
                        print("shutting down due to excessive ui crashing")
                        req_q.put(("STOP", ()))
                        for thread in threading.enumerate():
                            print(f"{thread.name}, is daemon: {thread.daemon}, id: {thread.ident}")
                        sys.exit()
                    else:
                        print("ui crash detected, restarting ui")
                        ui = multiprocessing.Process(target=execute, args=("ui_blob", "create_window", (shutdown, req_q, res_q)), name="UiProcess")
                        ui.start()
                else:
                    count2 = count2 + 1
                    if count2 == 20:
                        if count != 0:
                            count = count - 1
                        count2 = 0

    sd.start_send_hmd()
    sd.start_send_controllers()
    sd.device_scanner()
    threading.Thread(target=_run_devices, name="Device-Runner", daemon=True).start()

    headless = False

    if len(sys.argv) > 1 and sys.argv[1] == "True":
        headless = True

    if not headless:
        pipe = Settings_Pipe(req_q, res_q)
        threading.Thread(target=pipe.run, name="Settings-Pipe").start()
    
        ui = multiprocessing.Process(target=execute, args=("ui_blob", "create_window", (shutdown, req_q, res_q)), name="UiProcess")
        ui.start()

        heartbeat()
    else:
        while True:
            time.sleep(1) #SteamVR will close the program when SteamVR closes, through a method i dont know yet

#;P