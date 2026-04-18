"""
模块: main (CLI)

功能描述: YunxiAgent 命令行交互入口。
基于 Typer + Rich 提供美观的终端对话体验，
通过 AgentClient 与后端 FastAPI 服务进行 SSE 流式通信。
"""
import sys
import os

# 将项目根目录添加到 PYTHONPATH（确保 cli 包内模块可被正确导入）
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import typer
from rich.console import Console
from cli.client import AgentClient

app = typer.Typer(help="YunxiAgent 命令行交互工具")
console = Console()
client = AgentClient()


@app.command()
def start():
    """启动交互式终端，与 YunxiAgent 进行对话"""
    console.print("\n[bold cyan]========================================[/bold cyan]")
    console.print("[bold cyan]       YunxiAgent CLI 交互终端       [/bold cyan]")
    console.print("[bold cyan]========================================[/bold cyan]\n")

    # 向后端请求创建一个新的会话
    try:
        session_id = client.create_session()
        console.print(f"[dim]已建立对话会话: {session_id}[/dim]")
        console.print("[green]您可以开始提问了（输入 'exit' 退出）:[/green]\n")
    except Exception as e:
        console.print(f"[bold red]初始化失败: {str(e)}[/bold red]")
        return

    while True:
        try:
            # 接收用户输入
            user_input = console.input("[bold blue]You:[/bold blue] ")

            if user_input.strip().lower() in ["exit", "quit", ":q"]:
                console.print("\n[bold yellow]正在断开会话... 再见！[/bold yellow]")
                break

            if not user_input.strip():
                continue

            console.print("\n[bold magenta]Agent:[/bold magenta] ", end="")

            # 流式获取并打印模型回复
            for chunk in client.chat_stream(session_id, user_input):
                console.print(chunk, end="", highlight=False)

            console.print("\n")  # 回答结束后换行

        except KeyboardInterrupt:
            console.print("\n\n[bold red]操作被用户取消。[/bold red]")
            break
        except Exception as e:
            console.print(f"\n[bold red]运行时异常: {str(e)}[/bold red]")


if __name__ == "__main__":
    app()
