
import os
import discord
from discord.ext import commands

intents = discord.Intents.default()

bot = commands.Bot(
    command_prefix="!",
    intents=intents
)

@bot.event
async def on_ready():
    print(f"ERROR 404 Manager online: {bot.user}")
    await bot.tree.sync()

@bot.tree.command(
    name="status",
    description="Verifica se o ERROR 404 Manager está online"
)
async def status(interaction: discord.Interaction):
    await interaction.response.send_message(
        "✅ ERROR 404 Manager está funcionando!",
        ephemeral=True
    )

token = os.environ.get("DISCORD_TOKEN")

if not token:
    raise RuntimeError("Configure DISCORD_TOKEN na hospedagem.")

bot.run(token)
