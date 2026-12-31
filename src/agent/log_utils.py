import logging
import sys
from datetime import datetime

#定义了一个自定义日志格式化器，把python原始日志整理成统一格式，方便我们查看和排查Agent的问题
class JSONFormatter(logging.Formatter):

    def format(self, record):
        log_entry = {
            "timestamp": datetime.now().isoformat(),
            "level": record.levelname,
            "module": record.name,
            "message": record.getMessage(),
        }

        if record.exc_info:
            log_entry["exception"] = self.formatException(record.exc_info)

        return str(log_entry)

#创建或者获取一个日志记录器，并设置它把什么级别的日志，以什么格式，输出到哪里
def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)

    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JSONFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    """级别	用途	当前是否允许记录
        DEBUG	调试信息	否
        INFO	普通运行信息	是
        WARNING	警告信息	是
       ERROR	错误信息	是
       CRITICAL	严重错误	是"""

    return logger


agent_logger = get_logger("agent")
mcp_logger = get_logger("mcp")
sandbox_logger = get_logger("sandbox")
web_logger = get_logger("web")
middleware_logger = get_logger("middleware")