import os
from pathlib import Path
from dotenv import load_dotenv
#load_dotenv()会读取.env文件，把里面的配置加载到当前python进程的环境变量中

def get_env(key:str,default = None) -> str:
    return os.getenv(key,default)#get_env():读取一个配置，找不到就使用默认值


def get_env_int(key:str,default:int = 0) -> int:
    return int(os.getenv(key,str(default)))


def load_env():
    project_root = Path(__file__).parent.parent.parent
    env_file = project_root / ".env"
    if env_file.exists():
        load_dotenv(env_file,override=True)
    else:
        print(f"⚠️.env file not found at {env_file}")
load_env()






