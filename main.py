
import os
import asyncio
import discord
from discord.ext import commands
from aiohttp import web

intents = discord.Intents.default()

bot = commands.Bot(
    command_prefix="!",
    intents=intents
)

@bot.event
async def on_ready():
    print(f"ERROR 404 Manager online: {bot.user}")

@bot.tree.command(
    name="status",
    description="Verifica se o ERROR 404 Manager está online"
)
async def status(interaction: discord.Interaction):
    await interaction.response.send_message(
        "✅ ERROR 404 Manager está funcionando!",
        ephemeral=True
    )

async def health(request):
    return web.Response(text="ERROR 404 Manager iniciado")

async def main():
    token = os.environ.get("DISCORD_TOKEN")

    if not token:
        raise RuntimeError("DISCORD_TOKEN não configurado")

    app = web.Application()
    app.router.add_get("/", health)

    runner = web.AppRunner(app)
    await runner.setup()

    port = int(os.environ.get("PORT", "10000"))

    site = web.TCPSite(
        runner,
        host="0.0.0.0",
        port=port
    )

    await site.start()

    try:
        async with bot:
            await bot.login(token)
            await bot.tree.sync()
            await bot.connect()
    finally:
        await runner.cleanup()

asyncio.run(main())
