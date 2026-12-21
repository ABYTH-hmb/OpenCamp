"""Check a real Humble daemon and its node graph twice, using a single live node."""
import argparse
import os
import socket
import subprocess
import sys
import tempfile
import time
from importlib.metadata import version
from pathlib import Path
from xmlrpc.client import ServerProxy

NAME = 'task2_linger_probe'
NODE = '/' + NAME


def serve(directory):
    import rclpy
    rclpy.init(args=[])
    node = rclpy.create_node(NAME)
    try:
        print(f'Probe ready: {NODE} pid={os.getpid()}')
        (directory / 'ready').touch()
        while rclpy.ok() and not (directory / 'stop').exists():
            rclpy.spin_once(node, timeout_sec=0.3)
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


def cli(*args, expect):
    cmd = ['ros2', *args]
    print('$ ' + ' '.join(cmd))
    result = subprocess.run(cmd, stdout=subprocess.PIPE, text=True, timeout=180)
    print(result.stdout, end='')
    result.check_returncode()
    if expect not in result.stdout.splitlines():
        raise RuntimeError(f'Expected {expect!r} in output from {cmd!r}')


def listening(address):
    try:
        with socket.create_connection(address, timeout=3):
            return True
    except ConnectionRefusedError:
        return False


def check_node(proc):
    if proc.poll() is not None:
        raise RuntimeError(f'Probe exited early with status {proc.returncode}')


def discover(url, proc, timeout):
    deadline = time.monotonic() + timeout
    while True:
        check_node(proc)
        try:
            with ServerProxy(url) as daemon:
                graph = daemon.get_node_names_and_namespaces()
                if [NAME, '/'] in graph:
                    print(f'XML-RPC confirmed {NODE} pid={proc.pid}')
                    return
        except OSError as exc:
            graph = repr(exc)
        if time.monotonic() >= deadline:
            raise RuntimeError(f'Daemon did not discover {NODE}. Last response: {graph}')
        time.sleep(0.5)


def verify(domain, timeout):
    os.environ['ROS_DOMAIN_ID'] = str(domain)
    import ros2cli
    import rclpy
    from ros2cli.daemon import get_address, get_xmlrpc_server_url
    address = get_address()
    url = get_xmlrpc_server_url(address)
    print(f'Python {sys.version.split()[0]}, ros2cli {version("ros2cli")} at {ros2cli.__file__}')
    print(f'RMW={rclpy.get_rmw_implementation_identifier()} ROS_DOMAIN_ID={domain}')
    print(f'XML-RPC={url} node={NODE}')
    if listening(address):
        raise RuntimeError('Port already in use. Select an unused ROS_DOMAIN_ID.')
    socket.setdefaulttimeout(5)
    with tempfile.TemporaryDirectory(prefix='linger-', dir='/tmp') as tmp:
        directory = Path(tmp)
        proc = subprocess.Popen([sys.executable, '-u', str(Path(__file__).absolute()), '--node', tmp])
        ours = False
        try:
            deadline = time.monotonic() + 180
            while not (directory / 'ready').exists():
                check_node(proc)
                if time.monotonic() >= deadline:
                    raise RuntimeError('Probe startup timed out')
                time.sleep(0.3)
            for number in (1, 2):
                check_node(proc)
                print(f'--- daemon round {number} ---')
                cli('daemon', 'start', expect='The daemon has been started')
                ours = True
                discover(url, proc, timeout)
                cli('daemon', 'status', expect='The daemon is running')
                cli('node', 'list', expect=NODE)
                check_node(proc)
                cli('daemon', 'stop', expect='The daemon has been stopped')
                ours = False
                cli('daemon', 'status', expect='The daemon is not running')
                if listening(address):
                    raise RuntimeError('Daemon port still in use')
                check_node(proc)
        finally:
            if ours:
                try:
                    if listening(address):
                        cli('daemon', 'stop', expect='The daemon has been stopped')
                except Exception as exc:
                    print(f'Daemon cleanup failed: {exc}', file=sys.stderr)
            (directory / 'stop').touch()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        if proc.returncode:
            raise RuntimeError(f'Node exited with status {proc.returncode}')
    print('PASS: ROS 2 daemon start, node list, stop and restart')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--domain-id', type=int, default=96)
    parser.add_argument('--discovery-timeout', type=int, default=60)
    parser.add_argument('--node', type=Path)
    args = parser.parse_args()
    if not 0 <= args.domain_id <= 232 or args.discovery_timeout <= 0:
        parser.error('Unexpected domain ID or timeout')
    if args.node:
        serve(args.node)
    else:
        verify(args.domain_id, args.discovery_timeout)
