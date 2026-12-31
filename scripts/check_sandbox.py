"""在专用 Docker 引擎中创建临时沙箱，检查隔离与文件往返，最后回收。"""
import uuid

from src.agent.backends.sandbox_setup import SandboxConfig, create_secure_sandbox


def main():
    config = SandboxConfig(name="erp-acceptance-" + uuid.uuid4().hex)
    sandbox = create_secure_sandbox(config)
    try:
        info = sandbox._container.attrs["HostConfig"]
        if (info["NetworkMode"] != "none" or not info["ReadonlyRootfs"] or info["Privileged"]
                or "ALL" not in info["CapDrop"] or not info["Memory"] or not info["PidsLimit"]):
            raise RuntimeError("容器隔离参数不符合要求")
        result = sandbox.execute(
            "test $(id -u) = 1000 && test ! -e /var/run/docker.sock && "
            "test ! -w /etc && test -w /workspace && python3 -c 'import matplotlib,pandas'"
        )
        if result.exit_code != 0:
            raise RuntimeError(f"沙箱运行检查失败 {result.output[:250]}")
        if sandbox.execute("sleep 5", timeout=1).exit_code != 124:
            raise RuntimeError("任务超时未生效")
        payload = bytes(range(256)) * 1024
        sandbox.write_file("/workspace/output/sample.bin", payload)
        if sandbox.read_file_bytes("/workspace/output/sample.bin") != payload:
            raise RuntimeError("文件往返校验失败")
        print("PASS: non-root, read-only root, network none, resource limits, Python and 256 KiB round trip")
    finally:
        sandbox.destroy_container()


if __name__ == "__main__":
    main()
