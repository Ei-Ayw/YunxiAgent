import asyncio
import asyncpg
import os

async def clean():
    print("正在连接数据库...")
    conn = await asyncpg.connect(
        user='yunxi', 
        password='yunxi_password',
        database='yunxi_agent', 
        host='127.0.0.1', 
        port=15432
    )
    
    # 查找所有用户
    rows = await conn.fetch("SELECT id, username FROM users")
    print(f"找到 {len(rows)} 个账号待清理...")
    
    # 删除关联的 user_memory 文件
    for row in rows:
        uid = row['id']
        md_file = os.path.join("backend", "data", "user_memory", f"{uid}.md")
        if os.path.exists(md_file):
            os.remove(md_file)
            print(f"已清理用户 {row['username']} 的记忆文件")
            
    # 从数据库中彻底删除并级联清理所有相关数据(sessions等)
    await conn.execute("TRUNCATE TABLE users CASCADE")
    print("数据库清理完成！")
    await conn.close()

if __name__ == "__main__":
    asyncio.run(clean())
