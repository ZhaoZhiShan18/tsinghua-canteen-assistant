import os
import socket
import threading
import time
import webbrowser

import uvicorn

def open_when_ready(server, address):
    while not server.started and not server.should_exit:
        time.sleep(0.1)
    if server.started:
        webbrowser.open(address)

if __name__ == '__main__':
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        address = 'http://127.0.0.1:' + str(sock.getsockname()[1])
        print(address, flush=True)
        server = uvicorn.Server(uvicorn.Config('app.main:app', access_log=False))
        if not os.environ.get('CANTEEN_TEST_NO_BROWSER'):
            threading.Thread(target=open_when_ready, args=(server,address), daemon=True).start()
        server.run(sockets=[sock])
