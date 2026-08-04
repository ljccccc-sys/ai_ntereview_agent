"""
初始化默认管理员账号
运行方式: docker exec -it ai-interview-app python -m app.scripts.seed_admin
"""
import asyncio
from sqlalchemy import select
from app.core.config import settings
from app.db.session import async_session
from app.models.admin import Admin


async def seed():
    email = settings.ADMIN_EMAIL
    password = settings.ADMIN_INITIAL_PASSWORD
    if not password:
        raise RuntimeError("ADMIN_INITIAL_PASSWORD must be configured before seeding an admin")

    async with async_session() as db:
        # 检查管理员是否已存在
        result = await db.execute(select(Admin).where(Admin.email == email))
        if result.scalar_one_or_none():
            print("管理员已存在，跳过创建。")
            return

        admin = Admin(
            email=email,
            first_name="Admin",
            last_name="AIInterview",
            password=Admin.get_password_hash(password),
            role="superadmin",
            is_active=True
        )
        db.add(admin)
        await db.commit()
        print(f"默认管理员已创建: {email}")


if __name__ == "__main__":
    asyncio.run(seed())
