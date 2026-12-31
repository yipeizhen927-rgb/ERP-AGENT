#此文件即custom_opensandbox.py 给agent提供了一套操作Docker的Python的接口
#它是ERP-AGENT的Docker操作中心，负责让运行在python中的Agent能够连接Docker
# 然后去执行命令，操作文件，运行代码，传输文件


import docker
import base64
import io         #第一部分：导入工具和定义类
import tarfile
import json
from typing import Optional

from deepagents.backends.sandbox import (
    BaseSandbox, ExecuteResponse,
    FileDownloadResponse, FileUploadResponse,
)
from deepagents.backends import DEFAULT_EXECUTE_TIMEOUT
from ..log_utils import sandbox_logger
from ..config import SANDBOX_WORK_DIR

#创建一个叫CustomOpenSandbox的类，继承BaseSandbox

#第一部分：初始化和连接容器
class CustomOpenSandbox(BaseSandbox):
   #初始化Docker沙箱对象，接收三个配置，1.Docker容器叫什么名字，2.在Docker里面使用哪个工作文件夹3.默认超时时间
    def __init__(
        self,                       
        container_name: str = "erp-sandbox",
        work_dir: str = SANDBOX_WORK_DIR,#默认使用Docker里面的指定的路径作为工作目录
        timeout: int = DEFAULT_EXECUTE_TIMEOUT,
    ):
        self._container_name = container_name
        self._work_dir = work_dir              #把配置保存到当前对象中
        self._default_timeout = timeout        
        self._client: Optional[docker.DockerClient] = None     #初始化客户端
        self._container = None       #初始化容器引用
        self._connect()              #调用下面定义的连接方法

    def _connect(self):
        try:
            self._client = docker.from_env() #建立与Docker服务通信的客户端
            self._container = self._client.containers.get(self._container_name)#通过容器名称找到已经存在的容器

            if self._container.status != "running":
                raise RuntimeError(
                    f"Container '{self._container_name}' is not running "
                    f"(status: {self._container.status})"
                )
    #在Docker容器内部创建工作目录，文件夹已经存在则不重复创建
            self._container.exec_run(f"mkdir -p {self._work_dir}")
    #记录Docker连接日志，显示容器名称和ID的前12位
            sandbox_logger.info(
                f"Docker sandbox connected: {self._container_name} "
                f"({self._container.id[:12]})"
            )

        #如果python连接Docker时出现问题，就判断是什么错误，并告诉开发者为什么连接失败。

        #第一种异常：如果前面的try中出现了Docker对象不存在的异常，就执行下面的处理代码
        except docker.errors.NotFound:
            raise RuntimeError(
                f"Docker container '{self._container_name}' not found. "
                f"Please start it with:\n"
                f"  docker run -d --name {self._container_name} "
                f"-w {self._work_dir} python:3.11-slim sleep infinity"
            )
        #第二种异常：其他连接错误
        except Exception as e:
            raise RuntimeError(f"Failed to connect to Docker sandbox: {e}")



    @property
    def id(self) -> str:
        if self._container:
            return self._container.id[:12]
        return "disconnected"

    @property
    def container_id(self) -> str:
        if self._container:
            return self._container.id
        return ""

    @property
    def container_name(self) -> str:
        return self._container_name





    #第二部分：执行核心命令execute（），这是整个文件最重要的函数之一
    #前面找到容器以后，agent怎么让容器干活，就靠这个定义的execute的函数
    def execute(
        self,
        command: str,
        *,
        timeout: int | None = None,
    ) -> ExecuteResponse:


        #检查是否有容器对象
        if self._container is None:
            return ExecuteResponse(
                output="[沙箱未连接] 请先启动 Docker 容器",
                exit_code=-1,
            )


        #让Docker真正执行命令：
        try:
            exec_result = self._container.exec_run(
                cmd=["bash", "-c", f"cd {self._work_dir} && {command}"],
                demux=True,#让Docker把正常输入和错误输出分开返回
                workdir=self._work_dir,
            )
        #exit_code是命令的退出码
            exit_code = exec_result.exit_code
            stdout, stderr = exec_result.output#stdout保存正常输出的信息，stderr保存错误输出的信息。


        #116-149行，把上面的Docker返回的文字整理好，返回给Agent
            output_parts = []
            if stdout:#把Docker返回的正常输出转换成字符串，加入列表
                output_parts.append(
                    stdout.decode("utf-8", errors="replace")
                )
            if stderr:#把Docker返回的存在的错误输出转换成字符串，加入列表
                stderr_text = stderr.decode("utf-8", errors="replace")
                if stderr_text.strip():
                    output_parts.append(stderr_text)
        #如果列表里面有内容，就把这些内容拼成字符串；否则返回空字符串。
            output = "\n".join(output_parts) if output_parts else ""


             #防止output输出过多，采取截断机制
            truncated = False#没有截断
            max_bytes = 100_000
            if len(output) > max_bytes:
                output = output[:max_bytes] + "\n... [output truncated]"
                truncated = True#发生截断

             #返回统一结果+处理异常，ExecuteResponse负责封装执行结果
            return ExecuteResponse(
                output=output,
                exit_code=exit_code,
                truncated=truncated,
            )

        except Exception as e:
            sandbox_logger.error(f"Docker exec failed: {e}")
            return ExecuteResponse(
                output=f"[执行错误] {str(e)}",
                exit_code=-1,
            )






#第三部分：文件管理功能
    """读取文本文件
读取图片、PDF等文件的字节
写入文件
修改文件内容
列出目录内的文件
判断路径是否存在
判断是不是文件夹
按文件路径模式搜索
按文件内容搜索
创建目录/删除文件
复制/移动文件
复用文本读取功能
     """
    #cat：用来显示文件内容/此函数通过调用之前写好的execute（），让Docker执行cat命令来读取文件
    def read_file(self, path: str) -> str:
        resp = self.execute(f"cat '{path}'")
        if resp.exit_code != 0:
            raise FileNotFoundError(f"Cannot read file: {path} — {resp.output}")
        return resp.output

        
    #所有文件底层都是字节，read_file()把文件内容当作文本，返回str，
    #而read_file_bytes()保留文件的原始字节，返回bytes，
    #这样才能读取png图片，pdf，压缩包等文件。
    def read_file_bytes(self, path: str) -> bytes:#读取图片，pdf等二进制文件

        resp = self.execute(f"base64 '{path}'")#base64 '/workspace/charts/chart.png'（示例）
        #它会把图片的原始字节编码成Base64文本，再通过execute（）返回。
        if resp.exit_code != 0:
            raise FileNotFoundError(f"Cannot read file: {path} — {resp.output}")
        return base64.b64decode(resp.output.strip())#把前面传回来的base64字符串，还原成图片原始字节，然后返回给调用者


#base64是把字节变成便于文本传输的字符，utf-8是将文字转换为字节
#字符串先UTF-8，是因为Base64编码需要字节，字符串要先转换
#Docker里面要解码，是因为最终文件要保存原始数据，不能保存Base64文本


    #向Docker容器写入文件
    def write_file(self, path: str, content: str | bytes) -> str:
        #这行代码是从文件路径中提取父目录
        dir_path = "/".join(path.rstrip("/").split("/")[:-1]) or "/"
        self.execute(f"mkdir -p '{dir_path}'")#确保Docker容器中的“/workspace/output”（此为示例文件路径）文件夹存在

        if isinstance(content, str):#如果是字符串，就先把它转换成Base64编码，再通过execute（）让Docker执行命令，把内容还原并写入指定文件
            encoded = base64.b64encode(content.encode("utf-8")).decode("ascii")
            resp = self.execute(f"echo '{encoded}' | base64 -d > '{path}'")
        else:#如果content不是字符串，就按照二进制数据处理，将其编码后传给Docker，再解码并写入文件
            encoded = base64.b64encode(content).decode("ascii")
            resp = self.execute(f"echo '{encoded}' | base64 -d > '{path}'")

        if resp.exit_code != 0:
            raise IOError(f"Cannot write file: {path} — {resp.output}")
        return f"OK: {path}"




#列出Docker容器中指定目录下的文件和文件夹
    def list_dir(self, path: str = ".") -> list[str]:
        resp = self.execute(f"ls -1 '{path}'") #ls为列出目录内容，数字1表示每行显示一个文件或目录名称，
        if resp.exit_code != 0:
            raise FileNotFoundError(f"Cannot list dir: {path} — {resp.output}")
        items = [line.strip() for line in resp.output.strip().split("\n") if line.strip()]
        return items



#检查Docker中的文件或者文件夹是否存在
    def file_exists(self, path: str) -> bool:#-e检查路径是否存在，（路径就是告诉计算机一个文件或文件夹在哪里）
        resp = self.execute(f"test -e '{path}' && echo YES || echo NO")
        return "YES" in resp.output#这一行就是把Docker返回的文字转换成Python的布尔值

    def is_directory(self, path: str) -> bool:#-d检查指定路径是否为目录（文件夹）
        resp = self.execute(f"test -d '{path}' && echo YES || echo NO")
        return "YES" in resp.output


 #修改内容，此函数不直接操作Docker，而是服用read_file()和write_file（）
    def edit_file(self, path: str, old_text: str, new_text: str) -> str:
        content = self.read_file(path)#读取文件
        if old_text not in content:
            return f"Error: old_text not found in {path}"
        content = content.replace(old_text, new_text, 1)#修改文件
        return self.write_file(path, content)#写回文件


#根据指定的路径模式，在Docker容器中搜索匹配的普通文件
    def glob(self, pattern: str, base_path: str = ".") -> list[str]:
        resp = self.execute(f"find '{base_path}' -path '{pattern}' -type f 2>/dev/null | head -200")
        if resp.exit_code != 0:
            return []
        return [line.strip() for line in resp.output.strip().split("\n") if line.strip()]


#在Docker容器的文件中搜索指定文字，返回匹配的文本行
    def grep(self, pattern: str, path: str = ".", recursive: bool = True) -> list[str]:
        flag = "-rn" if recursive else "-n"
        resp = self.execute(f"grep {flag} '{pattern}' '{path}' 2>/dev/null | head -100")
        if resp.exit_code != 0:
            return []
        return [line.strip() for line in resp.output.strip().split("\n") if line.strip()]


#在Docker容器中创建目录
    def mkdir(self, path: str) -> str:
        resp = self.execute(f"mkdir -p '{path}'")
        if resp.exit_code != 0:
            raise IOError(f"Cannot mkdir: {path} — {resp.output}")
        return f"OK: {path}"
#删除Docker容器中的指定文件或目录
    def rm(self, path: str) -> str:
        resp = self.execute(f"rm -rf '{path}'")
        if resp.exit_code != 0:
            raise IOError(f"Cannot rm: {path} — {resp.output}")
        return f"OK: removed {path}"

#复制文件或文件夹
    def cp(self, src: str, dst: str) -> str:
        resp = self.execute(f"cp -r '{src}' '{dst}'")
        if resp.exit_code != 0:
            raise IOError(f"Cannot cp: {src} -> {dst} — {resp.output}")
        return f"OK: {src} -> {dst}"
#移动或重命名文件
    def mv(self, src: str, dst: str) -> str:
        resp = self.execute(f"mv '{src}' '{dst}'")
        if resp.exit_code != 0:
            raise IOError(f"Cannot mv: {src} -> {dst} — {resp.output}")
        return f"OK: {src} -> {dst}"


#复用read_file（）方法，读取Docker容器中的文本文件
    def cat(self, path: str) -> str:
        return self.read_file(path)
#通过execute（）让Docker执行pwd命令，返回当前工作目录


#-----------------第四部分：查看环境和安装依赖：让agent了解和准备自己的工作环境
    def pwd(self) -> str:
        resp = self.execute("pwd")
        return resp.output.strip()
#通过execute让Docker执行env命令，返回容器中的环境变量
    def env(self) -> str:
        resp = self.execute("env")
        return resp.output

#让Docker容器安装python第三方库
    def pip_install(self, package: str) -> str:
        resp = self.execute(f"pip install {package} -q", timeout=120)
        if resp.exit_code != 0:
            return f"pip install failed: {resp.output}"
        return f"OK: installed {package}"


#————--------------第五部分：运行代码：=文件写入能力+命令执行能力
    def python_exec(self, script: str) -> ExecuteResponse:
        self.write_file("/tmp/_sandbox_script.py", script)#把代码（script里面存放的代码）写入Docker容器的/tmp/_sandbox_script.py文件
        return self.execute("python /tmp/_sandbox_script.py", timeout=60)#让Docker运行这个环境



#将Go代码写入Docker中的临时文件，再执行Go程序
    def go_exec(self, code: str) -> ExecuteResponse:
        self.write_file("/tmp/_sandbox_main.go", code)
        return self.execute("cd /tmp && go run _sandbox_main.go", timeout=60)
#将JavaScript代码写入Docker中的临时文件，再通过Node.js执行
    def node_exec(self, code: str) -> ExecuteResponse:
        self.write_file("/tmp/_sandbox_script.js", code)
        return self.execute("node /tmp/_sandbox_script.js", timeout=60)





#---------第六部分：生命周期管理---------
#负责管理Docker容器的状态和资源
#检查Docker容器是否仍处于运行状态
    def ping(self) -> bool:
        try:#如果没有容器对象，就返回False #self._container = self._client.containers.get("erp-sandbox")此句话相当于拿到erp_sandbox的遥控器
            if self._container is None:
                return False
            #刷新容器状态，判断是否为running
            self._container.reload()
            return self._container.status == "running"
        except Exception:
            return False



#只断开管理连接，不停止，不删除真正的Docker容器。
    def destroy(self):
        self._container = None#把python当前保存的那个遥控器引用清空
        if self._client:
            self._client.close()#关闭遥控器与控制系统之间的通信连接，close是执行关闭操作
            self._client = None#不在保存Docker客户端对象，（不再保存这个遥控器管理中心）none是清除对象引用
        sandbox_logger.info("Docker sandbox disconnected")
#不光退出连接，还要把容器删除
    def destroy_container(self):
        if self._container:
            try:
                self._container.stop(timeout=5)
                self._container.remove(force=True)
                sandbox_logger.info(f"Container destroyed: {self._container_name}")
            except Exception as e:
                sandbox_logger.warning(f"Error destroying container: {e}")
            finally:#无论是否成功，都会执行
                self._container = None
        if self._client:
            self._client.close()
            self._client = None








#----------第七部分：文件上传与下载

#从Docker容器中批量读取文件，把文件内容转换回原始字节，并将每个文件的下载结果返回给python程序
    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        results = []#Docker——>Python
        for path in paths:
            try:
                resp = self.execute(f"base64 '{path}'")
                if resp.exit_code == 0 and resp.output.strip():
                    content = base64.b64decode(resp.output.strip())
                    results.append(FileDownloadResponse(path=path, content=content, error=None))
                else:
                    results.append(FileDownloadResponse(path=path, content=None, error="file_not_found"))#命令结果不符合成功条件
            except Exception as e:
                results.append(FileDownloadResponse(path=path, content=None, error=str(e)))#执行代码时抛出了异常
        return results





#把Docker容器中的文件保存到你的Mak上
    def download_file_to_host(self, remote_path: str, local_path: str) -> str:
        try:   #Docker->Mac
            content = self.read_file_bytes(remote_path)
            from pathlib import Path
            Path(local_path).parent.mkdir(parents=True, exist_ok=True)#确保mac目标文件夹存在
            Path(local_path).write_bytes(content)#write_bytes会把content中的字节数据写入指定文件
            return f"OK: {remote_path} -> {local_path}"
        except Exception as e:
            return f"Download failed: {e}"




#向Docker上传文件. 将多个文件逐个打成Tar包上传, Python->Docker
    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        results = []
        for path, content in files:#通过for循环，一个个取出需要上传的文件
            try:
                dir_name = "/".join(path.rstrip("/").split("/")[:-1]) or "/"
                file_name = path.split("/")[-1]

                tar_stream = io.BytesIO()#在电脑内存中创建一个可以存放字节的虚拟文件
                with tarfile.open(fileobj=tar_stream, mode="w") as tar:
                    info = tarfile.TarInfo(name=file_name)#用tarInfo记录文件名和文件大小
                    info.size = len(content)
                    tar.addfile(info, io.BytesIO(content))#把文件内容打包到内存中的TAR归档
                tar_stream.seek(0)

                self._container.put_archive(dir_name, tar_stream.read())#用put_archive把tar数据上传到docker
                results.append(FileUploadResponse(path=path, error=None))#用FileUploadResponse记录每个文件成功还是失败
            except Exception as e:
                results.append(FileUploadResponse(path=path, error=str(e)))
        return results




#Mac->Docker把整个文件夹打包上传
#本地文件夹——tarfile打包压缩——BytesIO存放在内存——seek（0）回到开头——put_archive（）上传Docker
    def upload_directory(self, local_dir: str, remote_dir: str) -> str:
        from pathlib import Path
        local_path = Path(local_dir)
        if not local_path.exists():#检查本地文件夹是否存在
            return f"Error: local directory not found: {local_dir}"

        tar_stream = io.BytesIO()#在python内存中准备了一个可以存放字节数据的虚拟文件
        with tarfile.open(fileobj=tar_stream, mode="w:gz") as tar:#tarfile是自带的TAR文件打包工具库，fileobj指定把打包数据写到哪里，mode：“w：gz”是以gzip压缩方式写入TAR归档
            tar.add(str(local_path), arcname=".")#往tar归档里添加文件或文件夹
        tar_stream.seek(0)

        try:
            self.execute(f"mkdir -p '{remote_dir}'")
            self._container.put_archive(remote_dir, tar_stream.read())
            return f"OK: uploaded {local_dir} -> {remote_dir}"
        except Exception as e:
            return f"Upload directory failed: {e}"



DockerSandboxBackend = CustomOpenSandbox