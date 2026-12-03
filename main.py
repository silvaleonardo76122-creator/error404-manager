
import os
import asyncio
import discord
from discord.ext import commands
from discord import app_commands
from aiohttp import web

intents = discord.Intents.default()

bot = commands.Bot(command_prefix="!", intents=intents)

limpeza = {
    "ativa": False,
    "apagadas": 0,
    "canal": "Nenhum",
    "resultado": "Nenhuma limpeza iniciada."
}


@bot.event
async def on_ready():
    print(f"ERROR 404 Manager online: {bot.user}")


@bot.tree.command(
    name="status",
    description="Verifica se o bot está funcionando"
)
async def status(interaction: discord.Interaction):
    await interaction.response.send_message(
        "✅ ERROR 404 Manager está funcionando!",
        ephemeral=True
    )


async def executar_limpeza(canais):
    limpeza["ativa"] = True
    limpeza["apagadas"] = 0
    limpeza["resultado"] = "Limpeza em andamento."

    try:
        for canal in canais:
            limpeza["canal"] = canal.name

            async for mensagem in canal.history(limit=None):
                try:
                    await mensagem.delete()
                    limpeza["apagadas"] += 1

                except discord.NotFound:
                    continue

                except discord.Forbidden:
                    limpeza["resultado"] = (
                        f"Sem permissão para apagar em #{canal.name}"
                    )
                    return

                except discord.HTTPException as erro:
                    limpeza["resultado"] = (
                        f"Erro em #{canal.name}: {erro}"
                    )
                    return

        limpeza["resultado"] = (
            f"Concluído! {limpeza['apagadas']} mensagens apagadas."
        )

    except Exception as erro:
        limpeza["resultado"] = f"Erro: {erro}"

    finally:
        limpeza["ativa"] = False
        limpeza["canal"] = "Nenhum"


class ConfirmarLimpeza(discord.ui.View):
    def __init__(self, usuario_id, canais):
        super().__init__(timeout=120)
        self.usuario_id = usuario_id
        self.canais = canais

    async def interaction_check(self, interaction):
        if interaction.user.id != self.usuario_id:
            await interaction.response.send_message(
                "Este painel pertence a outro administrador.",
                ephemeral=True
            )
            return False
        return True

    @discord.ui.button(
        label="CONFIRMAR EXCLUSÃO",
        style=discord.ButtonStyle.danger,
        emoji="🗑️"
    )
    async def confirmar(self, interaction, button):
        if limpeza["ativa"]:
            await interaction.response.send_message(
                "Já existe uma limpeza em andamento.",
                ephemeral=True
            )
            return

        for canal in self.canais:
            permissoes = canal.permissions_for(
                interaction.guild.me
            )

            if not (
                permissoes.view_channel
                and permissoes.read_message_history
                and permissoes.manage_messages
            ):
                await interaction.response.send_message(
                    f"Faltam permissões em {canal.mention}.",
                    ephemeral=True
                )
                return

        self.clear_items()

        await interaction.response.edit_message(
            content=(
                "🧹 Limpeza iniciada!\n"
                "Use `/limpeza_status` para acompanhar."
            ),
            view=self
        )

        limpeza["ativa"] = True
        asyncio.create_task(
            executar_limpeza(self.canais)
        )

    @discord.ui.button(
        label="CANCELAR",
        style=discord.ButtonStyle.secondary,
        emoji="❌"
    )
    async def cancelar(self, interaction, button):
        self.clear_items()
        await interaction.response.edit_message(
            content="Operação cancelada. Nada foi apagado.",
            view=self
        )


class SelecionarCanais(discord.ui.ChannelSelect):
    def __init__(self, usuario_id):
        super().__init__(
            placeholder="Escolha os canais para limpar",
            channel_types=[discord.ChannelType.text],
            min_values=1,
            max_values=10
        )
        self.usuario_id = usuario_id

    async def callback(self, interaction):
        if interaction.user.id != self.usuario_id:
            await interaction.response.send_message(
                "Este painel não pertence a você.",
                ephemeral=True
            )
            return

        canais = self.values
        nomes = "\n".join(
            canal.mention for canal in canais
        )

        await interaction.response.send_message(
            "⚠️ ATENÇÃO: EXCLUSÃO PERMANENTE\n\n"
            f"Canais selecionados:\n{nomes}\n\n"
            "Todas as mensagens acessíveis nesses canais, "
            "inclusive as antigas, serão apagadas.\n\n"
            "Deseja realmente continuar?",
            view=ConfirmarLimpeza(
                self.usuario_id, canais
            ),
            ephemeral=True
        )


class PainelLimpeza(discord.ui.View):
    def __init__(self, usuario_id):
        super().__init__(timeout=180)
        self.add_item(SelecionarCanais(usuario_id))


@bot.tree.command(
    name="limpar",
    description="Abre o painel de limpeza de canais"
)
@app_commands.default_permissions(manage_messages=True)
@app_commands.checks.has_permissions(manage_messages=True)
async def limpar(interaction: discord.Interaction):
    if limpeza["ativa"]:
        await interaction.response.send_message(
            "Uma limpeza já está em andamento.",
            ephemeral=True
        )
        return

    await interaction.response.send_message(
        "🧹 PAINEL DE LIMPEZA — ERROR 404\n\n"
        "Selecione até 10 canais.\n"
        "Nenhuma mensagem será apagada sem confirmação.",
        view=PainelLimpeza(interaction.user.id),
        ephemeral=True
    )


@bot.tree.command(
    name="limpeza_status",
    description="Consulta o andamento da limpeza"
)
@app_commands.default_permissions(manage_messages=True)
@app_commands.checks.has_permissions(manage_messages=True)
async def limpeza_status(interaction: discord.Interaction):
    await interaction.response.send_message(
        "🧹 STATUS DA LIMPEZA\n\n"
        f"Em andamento: {'Sim' if limpeza['ativa'] else 'Não'}\n"
        f"Canal atual: {limpeza['canal']}\n"
        f"Mensagens apagadas: {limpeza['apagadas']}\n"
        f"Resultado: {limpeza['resultado']}",
        ephemeral=True
    )


async def health(request):
    return web.Response(text="ERROR 404 Manager online")


async def iniciar_web():
    app = web.Application()
    app.router.add_get("/", health)

    runner = web.AppRunner(app)
    await runner.setup()

    porta = int(os.environ.get("PORT", "10000"))

    site = web.TCPSite(
        runner, "0.0.0.0", porta
    )
    await site.start()

    return runner


async def main():
    token = os.environ.get("DISCORD_TOKEN")

    if not token:
        raise RuntimeError("DISCORD_TOKEN não configurado")

    runner = await iniciar_web()

    try:
        async with bot:
            await bot.login(token)
            await bot.tree.sync()
            await bot.connect()
    finally:
        await runner.cleanup()


asyncio.run(main())
