
import os
import asyncio
import logging

import discord
from discord.ext import commands
from discord import app_commands
from aiohttp import web

# =====================================
# ERROR 404 MANAGER
# =====================================

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("error404")

intents = discord.Intents.default()

bot = commands.Bot(
    command_prefix="!",
    intents=intents
)

# Controle da limpeza em andamento
limpeza = {
    "ativa": False,
    "parar": False,
    "apagadas": 0,
    "canal": "Nenhum",
    "resultado": "Nenhuma limpeza iniciada.",
    "usuario_id": None,
    "tarefa": None
}


# =====================================
# INICIALIZAÇÃO
# =====================================

@bot.event
async def on_ready():
    logger.info(
        "ERROR 404 Manager online: %s",
        bot.user
    )


@bot.tree.command(
    name="status",
    description="Verifica se o bot está online"
)
async def status(interaction: discord.Interaction):
    await interaction.response.send_message(
        "✅ ERROR 404 Manager está online!",
        ephemeral=True
    )


# =====================================
# PERMISSÕES
# =====================================

def usuario_autorizado(interaction):
    if not interaction.guild:
        return False

    return interaction.user.guild_permissions.manage_messages


def verificar_canais(guild, canais_ids):
    membro_bot = guild.me

    if membro_bot is None:
        raise ValueError(
            "Não foi possível identificar o bot no servidor."
        )

    canais = []

    for canal_id in canais_ids:
        canal = guild.get_channel(canal_id)

        if not isinstance(canal, discord.TextChannel):
            raise ValueError(
                "Um dos canais não existe ou não é de texto."
            )

        permissoes = canal.permissions_for(membro_bot)

        if not (
            permissoes.view_channel
            and permissoes.read_message_history
            and permissoes.manage_messages
        ):
            raise ValueError(
                f"Faltam permissões em #{canal.name}."
            )

        canais.append(canal)

    return canais


# =====================================
# EXECUÇÃO DA LIMPEZA
# =====================================

async def executar_limpeza(canais):
    try:
        for canal in canais:

            if limpeza["parar"]:
                break

            limpeza["canal"] = canal.name

            logger.info(
                "Iniciando limpeza: %s",
                canal.name
            )

            async for mensagem in canal.history(
                limit=None,
                oldest_first=False
            ):
                if limpeza["parar"]:
                    break

                try:
                    # Exclusão individual:
                    # funciona também com mensagens antigas.
                    await mensagem.delete()

                    limpeza["apagadas"] += 1

                    if limpeza["apagadas"] % 50 == 0:
                        logger.info(
                            "Mensagens apagadas: %s",
                            limpeza["apagadas"]
                        )

                except discord.NotFound:
                    # Mensagem já excluída
                    continue

                except discord.Forbidden:
                    limpeza["resultado"] = (
                        "Sem permissão para apagar "
                        f"mensagens em #{canal.name}."
                    )
                    return

                except discord.HTTPException as erro:
                    limpeza["resultado"] = (
                        f"Erro em #{canal.name}: {erro}"
                    )
                    logger.exception(
                        "Erro HTTP durante a limpeza"
                    )
                    return

        if limpeza["parar"]:
            limpeza["resultado"] = (
                "Limpeza interrompida. "
                f"{limpeza['apagadas']} mensagens "
                "já foram apagadas."
            )
        else:
            limpeza["resultado"] = (
                "Limpeza concluída! "
                f"{limpeza['apagadas']} mensagens apagadas."
            )

    except asyncio.CancelledError:
        limpeza["resultado"] = (
            "Limpeza interrompida pelo sistema. "
            f"{limpeza['apagadas']} mensagens apagadas."
        )
        raise

    except Exception:
        logger.exception(
            "Erro inesperado durante a limpeza"
        )
        limpeza["resultado"] = (
            "Ocorreu um erro inesperado. "
            "Consulte os Logs do Render."
        )

    finally:
        limpeza["ativa"] = False
        limpeza["canal"] = "Nenhum"
        limpeza["tarefa"] = None

        logger.info(limpeza["resultado"])


# =====================================
# PAINEL DE CONFIRMAÇÃO
# =====================================

class ConfirmarLimpeza(discord.ui.View):

    def __init__(self, usuario_id, guild_id, canais_ids):
        super().__init__(timeout=180)

        self.usuario_id = usuario_id
        self.guild_id = guild_id
        self.canais_ids = canais_ids

    async def interaction_check(self, interaction):
        if interaction.user.id != self.usuario_id:
            await interaction.response.send_message(
                "❌ Este painel pertence a outro usuário.",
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

        # Reconhece imediatamente a interação
        await interaction.response.defer(
            ephemeral=True
        )

        if not usuario_autorizado(interaction):
            await interaction.edit_original_response(
                content="❌ Você não tem permissão.",
                view=None
            )
            return

        if (
            not interaction.guild
            or interaction.guild.id != self.guild_id
        ):
            await interaction.edit_original_response(
                content="❌ Servidor inválido.",
                view=None
            )
            return

        if limpeza["ativa"]:
            await interaction.edit_original_response(
                content="⚠️ Já existe uma limpeza em andamento.",
                view=None
            )
            return

        try:
            canais = verificar_canais(
                interaction.guild,
                self.canais_ids
            )

        except ValueError as erro:
            await interaction.edit_original_response(
                content=f"❌ {erro}",
                view=None
            )
            return

        # Reserva a operação antes de iniciar a tarefa
        limpeza["ativa"] = True
        limpeza["parar"] = False
        limpeza["apagadas"] = 0
        limpeza["canal"] = "Preparando..."
        limpeza["resultado"] = "Limpeza iniciada."
        limpeza["usuario_id"] = interaction.user.id

        # Retira os botões para impedir outro clique
        self.clear_items()

        try:
            await interaction.edit_original_response(
                content=(
                    "🧹 **LIMPEZA INICIADA!**\n\n"
                    "O bot está apagando as mensagens.\n"
                    "Isso inclui mensagens antigas.\n\n"
                    "Use `/limpeza_status` para acompanhar.\n"
                    "Use `/parar_limpeza` para interromper."
                ),
                view=self
            )

        except Exception:
            limpeza["ativa"] = False
            limpeza["resultado"] = (
                "Não foi possível iniciar a limpeza."
            )
            logger.exception(
                "Falha ao atualizar painel de confirmação"
            )
            return

        limpeza["tarefa"] = asyncio.create_task(
            executar_limpeza(canais)
        )

    @discord.ui.button(
        label="CANCELAR",
        style=discord.ButtonStyle.secondary,
        emoji="❌"
    )
    async def cancelar(self, interaction, button):
        self.clear_items()

        await interaction.response.edit_message(
            content=(
                "✅ Operação cancelada.\n"
                "Nenhuma limpeza foi iniciada "
                "por este painel."
            ),
            view=self
        )


# =====================================
# SELETOR DE CANAIS
# =====================================

class SelecionarCanais(discord.ui.ChannelSelect):

    def __init__(self, usuario_id, guild_id):
        super().__init__(
            placeholder="Selecione os canais para limpar",
            channel_types=[
                discord.ChannelType.text
            ],
            min_values=1,
            max_values=10
        )

        self.usuario_id = usuario_id
        self.guild_id = guild_id

    async def callback(self, interaction):

        await interaction.response.defer(
            ephemeral=True
        )

        if interaction.user.id != self.usuario_id:
            await interaction.followup.send(
                "❌ Este painel não pertence a você.",
                ephemeral=True
            )
            return

        if not usuario_autorizado(interaction):
            await interaction.followup.send(
                "❌ Você não tem permissão.",
                ephemeral=True
            )
            return

        canais_ids = [
            canal.id for canal in self.values
        ]

        nomes = "\n".join(
            f"• <#{canal_id}>"
            for canal_id in canais_ids
        )

        await interaction.followup.send(
            "⚠️ **CONFIRMAÇÃO DE LIMPEZA**\n\n"
            "**Canais selecionados:**\n"
            f"{nomes}\n\n"
            "🗑️ Todas as mensagens acessíveis "
            "serão apagadas, inclusive as de "
            "mais de um ano.\n\n"
            "📌 Mensagens fixadas também "
            "serão apagadas.\n\n"
            "🚨 **ESSA AÇÃO É IRREVERSÍVEL!**\n\n"
            "Deseja realmente continuar?",
            view=ConfirmarLimpeza(
                self.usuario_id,
                self.guild_id,
                canais_ids
            ),
            ephemeral=True
        )


class PainelLimpeza(discord.ui.View):

    def __init__(self, usuario_id, guild_id):
        super().__init__(timeout=180)

        self.add_item(
            SelecionarCanais(
                usuario_id,
                guild_id
            )
        )


# =====================================
# COMANDO /LIMPAR
# =====================================

@bot.tree.command(
    name="limpar",
    description="Abre o painel de limpeza de mensagens"
)
@app_commands.guild_only()
@app_commands.default_permissions(
    manage_messages=True
)
@app_commands.checks.has_permissions(
    manage_messages=True
)
async def limpar(interaction: discord.Interaction):

    if limpeza["ativa"]:
        await interaction.response.send_message(
            "⚠️ Já existe uma limpeza em andamento.",
            ephemeral=True
        )
        return

    await interaction.response.send_message(
        "🧹 **ERROR 404 — PAINEL DE LIMPEZA**\n\n"
        "Selecione de 1 a 10 canais.\n\n"
        "O bot poderá apagar mensagens "
        "recentes e antigas.\n\n"
        "⚠️ Nenhuma mensagem será apagada "
        "antes da confirmação.",
        view=PainelLimpeza(
            interaction.user.id,
            interaction.guild.id
        ),
        ephemeral=True
    )


# =====================================
# COMANDO /LIMPEZA_STATUS
# =====================================

@bot.tree.command(
    name="limpeza_status",
    description="Mostra o progresso da limpeza"
)
@app_commands.guild_only()
@app_commands.default_permissions(
    manage_messages=True
)
@app_commands.checks.has_permissions(
    manage_messages=True
)
async def limpeza_status(interaction: discord.Interaction):

    situacao = (
        "🟢 Em andamento"
        if limpeza["ativa"]
        else "⚪ Parada"
    )

    await interaction.response.send_message(
        "🧹 **STATUS DA LIMPEZA**\n\n"
        f"**Situação:** {situacao}\n"
        f"**Canal:** {limpeza['canal']}\n"
        f"**Mensagens apagadas:** "
        f"{limpeza['apagadas']}\n\n"
        f"**Resultado:** {limpeza['resultado']}",
        ephemeral=True
    )


# =====================================
# COMANDO /PARAR_LIMPEZA
# =====================================

@bot.tree.command(
    name="parar_limpeza",
    description="Solicita a interrupção da limpeza"
)
@app_commands.guild_only()
@app_commands.default_permissions(
    manage_messages=True
)
@app_commands.checks.has_permissions(
    manage_messages=True
)
async def parar_limpeza(interaction: discord.Interaction):

    if not limpeza["ativa"]:
        await interaction.response.send_message(
            "Não existe limpeza em andamento.",
            ephemeral=True
        )
        return

    limpeza["parar"] = True

    await interaction.response.send_message(
        "🛑 Interrupção solicitada.\n"
        "O bot vai parar assim que possível.\n"
        "As mensagens já apagadas "
        "não podem ser recuperadas.",
        ephemeral=True
    )


# =====================================
# SERVIDOR HTTP PARA O RENDER
# =====================================

async def health(request):
    return web.Response(
        text="ERROR 404 Manager iniciado"
    )


async def iniciar_web():

    app = web.Application()

    app.router.add_get("/", health)

    runner = web.AppRunner(app)
    await runner.setup()

    porta = int(
        os.environ.get("PORT", "10000")
    )

    site = web.TCPSite(
        runner,
        host="0.0.0.0",
        port=porta
    )

    await site.start()

    logger.info(
        "Servidor HTTP iniciado na porta %s",
        porta
    )

    return runner


# =====================================
# EXECUÇÃO PRINCIPAL
# =====================================

async def main():

    token = os.environ.get("DISCORD_TOKEN")

    if not token:
        raise RuntimeError(
            "DISCORD_TOKEN não configurado."
        )

    runner = await iniciar_web()

    try:
        async with bot:
            await bot.login(token)

            await bot.tree.sync()

            logger.info(
                "Comandos sincronizados."
            )

            await bot.connect()

    finally:
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
