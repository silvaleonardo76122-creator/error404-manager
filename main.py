import os
import json
import asyncio
import logging
from pathlib import Path

import discord
from discord.ext import commands
from discord import app_commands
from aiohttp import web

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger('error404')

intents = discord.Intents.default()
intents.members = True
bot = commands.Bot(command_prefix='!', intents=intents)

CONFIG_FILE = Path('boas_vindas_config.json')

def carregar_config():
    try:
        if CONFIG_FILE.exists():
            with CONFIG_FILE.open('r', encoding='utf-8') as arquivo:
                dados = json.load(arquivo)
                return dados if isinstance(dados, dict) else {}
    except (OSError, ValueError):
        logger.exception('Falha ao carregar configuracoes')
    return {}

config = carregar_config()

def salvar_config():
    temporario = CONFIG_FILE.with_suffix('.tmp')
    with temporario.open('w', encoding='utf-8') as arquivo:
        json.dump(config, arquivo, ensure_ascii=False, indent=2)
    temporario.replace(CONFIG_FILE)

def config_servidor(guild_id):
    return config.setdefault(str(guild_id), {
        'boas_vindas_canal': None,
        'despedidas_canal': None,
        'boas_vindas_texto': 'Bem-vindo(a) ao **ERROR 404**, {membro}! ⚔️\nVocê é o membro número **{total}**. Prepare-se para fazer história com o clã!',
        'despedidas_texto': '**{nome}** saiu do **ERROR 404**. 🛡️\nAgora somos **{total}** integrantes.'
    })

def formatar_mensagem(modelo, membro, mencionar=False):
    valores = {
        'membro': membro.mention if mencionar else discord.utils.escape_markdown(membro.display_name),
        'nome': discord.utils.escape_markdown(membro.display_name),
        'total': str(membro.guild.member_count or len(membro.guild.members)),
        'servidor': discord.utils.escape_markdown(membro.guild.name),
    }
    for chave, valor in valores.items():
        modelo = modelo.replace('{' + chave + '}', valor)
    return modelo[:1900]

limpeza = {
    'ativa': False,
    'parar': False,
    'apagadas': 0,
    'canal': 'Nenhum',
    'resultado': 'Nenhuma limpeza iniciada.',
    'usuario_id': None,
    'tarefa': None
}

@bot.event
async def on_ready():
    logger.info('ERROR 404 Manager online: %s', bot.user)

@bot.event
async def on_member_join(member: discord.Member):
    dados = config_servidor(member.guild.id)
    canal_id = dados.get('boas_vindas_canal')
    if not canal_id:
        return
    canal = member.guild.get_channel(canal_id)
    if not isinstance(canal, discord.TextChannel):
        return
    try:
        await canal.send(
            formatar_mensagem(dados['boas_vindas_texto'], member, mencionar=True),
            allowed_mentions=discord.AllowedMentions(users=[member], roles=False, everyone=False)
        )
    except discord.HTTPException:
        logger.exception('Erro ao enviar boas-vindas no servidor %s', member.guild.id)

@bot.event
async def on_member_remove(member: discord.Member):
    dados = config_servidor(member.guild.id)
    canal_id = dados.get('despedidas_canal')
    if not canal_id:
        return
    canal = member.guild.get_channel(canal_id)
    if not isinstance(canal, discord.TextChannel):
        return
    try:
        await canal.send(
            formatar_mensagem(dados['despedidas_texto'], member),
            allowed_mentions=discord.AllowedMentions.none()
        )
    except discord.HTTPException:
        logger.exception('Erro ao enviar despedida no servidor %s', member.guild.id)

@bot.tree.command(name='status', description='Verifica se o bot está online')
async def status(interaction: discord.Interaction):
    await interaction.response.send_message('✅ ERROR 404 Manager está online!', ephemeral=True)

# =====================================
# CONFIGURACAO DE ENTRADA E SAIDA
# =====================================

@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.checks.has_permissions(manage_guild=True)
@bot.tree.command(name='configurar_boas_vindas', description='Escolhe o canal das boas-vindas')
@app_commands.describe(canal='Canal para anunciar novos integrantes')
async def configurar_boas_vindas(interaction: discord.Interaction, canal: discord.TextChannel):
    dados = config_servidor(interaction.guild.id)
    dados['boas_vindas_canal'] = canal.id
    try:
        salvar_config()
    except OSError:
        logger.exception('Falha ao salvar configuracao')
        await interaction.response.send_message('⚠️ Não consegui salvar a configuração.', ephemeral=True)
        return
    await interaction.response.send_message(f'✅ Boas-vindas configuradas em {canal.mention}.', ephemeral=True)

@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.checks.has_permissions(manage_guild=True)
@bot.tree.command(name='configurar_despedidas', description='Escolhe o canal das despedidas')
@app_commands.describe(canal='Canal para anunciar a saída de integrantes')
async def configurar_despedidas(interaction: discord.Interaction, canal: discord.TextChannel):
    dados = config_servidor(interaction.guild.id)
    dados['despedidas_canal'] = canal.id
    try:
        salvar_config()
    except OSError:
        logger.exception('Falha ao salvar configuracao')
        await interaction.response.send_message('⚠️ Não consegui salvar a configuração.', ephemeral=True)
        return
    await interaction.response.send_message(f'✅ Despedidas configuradas em {canal.mention}.', ephemeral=True)

@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.checks.has_permissions(manage_guild=True)
@bot.tree.command(name='mensagem_boas_vindas', description='Personaliza o texto das boas-vindas')
@app_commands.describe(texto='Use {membro}, {nome}, {total} ou {servidor}')
async def mensagem_boas_vindas(interaction: discord.Interaction, texto: str):
    if len(texto) > 1800:
        await interaction.response.send_message('❌ Limite de 1800 caracteres.', ephemeral=True)
        return
    config_servidor(interaction.guild.id)['boas_vindas_texto'] = texto
    try:
        salvar_config()
    except OSError:
        logger.exception('Falha ao salvar configuracao')
        await interaction.response.send_message('⚠️ Não consegui salvar a configuração.', ephemeral=True)
        return
    await interaction.response.send_message('✅ Mensagem de boas-vindas atualizada.', ephemeral=True)

@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.checks.has_permissions(manage_guild=True)
@bot.tree.command(name='mensagem_despedidas', description='Personaliza o texto das despedidas')
@app_commands.describe(texto='Use {nome}, {total} ou {servidor}')
async def mensagem_despedidas(interaction: discord.Interaction, texto: str):
    if len(texto) > 1800:
        await interaction.response.send_message('❌ Limite de 1800 caracteres.', ephemeral=True)
        return
    config_servidor(interaction.guild.id)['despedidas_texto'] = texto
    try:
        salvar_config()
    except OSError:
        logger.exception('Falha ao salvar configuracao')
        await interaction.response.send_message('⚠️ Não consegui salvar a configuração.', ephemeral=True)
        return
    await interaction.response.send_message('✅ Mensagem de despedida atualizada.', ephemeral=True)

@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.checks.has_permissions(manage_guild=True)
@bot.tree.command(name='testar_boas_vindas', description='Envia uma mensagem de teste no canal configurado')
async def testar_boas_vindas(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    dados = config_servidor(interaction.guild.id)
    canal = interaction.guild.get_channel(dados.get('boas_vindas_canal') or 0)
    if not isinstance(canal, discord.TextChannel):
        await interaction.followup.send('⚠️ Configure primeiro o canal com /configurar_boas_vindas.', ephemeral=True)
        return
    try:
        await canal.send(
            '🧪 **TESTE DE BOAS-VINDAS**\n' + formatar_mensagem(dados['boas_vindas_texto'], interaction.user),
            allowed_mentions=discord.AllowedMentions.none()
        )
        await interaction.followup.send(f'✅ Teste enviado em {canal.mention}.', ephemeral=True)
    except discord.HTTPException:
        logger.exception('Falha no teste de boas-vindas')
        await interaction.followup.send('❌ Não consegui enviar. Verifique as permissões do bot nesse canal.', ephemeral=True)

@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.checks.has_permissions(manage_guild=True)
@bot.tree.command(name='desativar_avisos', description='Desativa avisos de entrada ou saída')
@app_commands.choices(tipo=[
    app_commands.Choice(name='Boas-vindas', value='entrada'),
    app_commands.Choice(name='Despedidas', value='saida'),
    app_commands.Choice(name='Ambos', value='ambos'),
])
async def desativar_avisos(interaction: discord.Interaction, tipo: app_commands.Choice[str]):
    dados = config_servidor(interaction.guild.id)
    if tipo.value in ('entrada', 'ambos'):
        dados['boas_vindas_canal'] = None
    if tipo.value in ('saida', 'ambos'):
        dados['despedidas_canal'] = None
    try:
        salvar_config()
    except OSError:
        logger.exception('Falha ao salvar configuracao')
        await interaction.response.send_message('⚠️ Não consegui salvar a configuração.', ephemeral=True)
        return
    await interaction.response.send_message('✅ Avisos desativados conforme solicitado.', ephemeral=True)

# =====================================
# LIMPEZA - MANTIDA
# =====================================

def usuario_autorizado(interaction):
    return bool(interaction.guild and interaction.user.guild_permissions.manage_messages)

def verificar_canais(guild, canais_ids):
    membro_bot = guild.me
    if membro_bot is None:
        raise ValueError('Não foi possível identificar o bot no servidor.')
    canais = []
    for canal_id in canais_ids:
        canal = guild.get_channel(canal_id)
        if not isinstance(canal, discord.TextChannel):
            raise ValueError('Um dos canais não existe ou não é de texto.')
        permissoes = canal.permissions_for(membro_bot)
        if not (permissoes.view_channel and permissoes.read_message_history and permissoes.manage_messages):
            raise ValueError(f'Faltam permissões em #{canal.name}.')
        canais.append(canal)
    return canais

async def executar_limpeza(canais):
    try:
        for canal in canais:
            if limpeza['parar']:
                break
            limpeza['canal'] = canal.name
            logger.info('Iniciando limpeza: %s', canal.name)
            async for mensagem in canal.history(limit=None, oldest_first=False):
                if limpeza['parar']:
                    break
                try:
                    await mensagem.delete()
                    limpeza['apagadas'] += 1
                    if limpeza['apagadas'] % 50 == 0:
                        logger.info('Mensagens apagadas: %s', limpeza['apagadas'])
                except discord.NotFound:
                    continue
                except discord.Forbidden:
                    limpeza['resultado'] = f'Sem permissão para apagar mensagens em #{canal.name}.'
                    return
                except discord.HTTPException as erro:
                    limpeza['resultado'] = f'Erro em #{canal.name}: {erro}'
                    logger.exception('Erro HTTP durante a limpeza')
                    return
        if limpeza['parar']:
            limpeza['resultado'] = f"Limpeza interrompida. {limpeza['apagadas']} mensagens já foram apagadas."
        else:
            limpeza['resultado'] = f"Limpeza concluída! {limpeza['apagadas']} mensagens apagadas."
    except asyncio.CancelledError:
        limpeza['resultado'] = f"Limpeza interrompida pelo sistema. {limpeza['apagadas']} mensagens apagadas."
        raise
    except Exception:
        logger.exception('Erro inesperado durante a limpeza')
        limpeza['resultado'] = 'Ocorreu um erro inesperado. Consulte os Logs do Render.'
    finally:
        limpeza['ativa'] = False
        limpeza['canal'] = 'Nenhum'
        limpeza['tarefa'] = None
        logger.info(limpeza['resultado'])

class ConfirmarLimpeza(discord.ui.View):
    def __init__(self, usuario_id, guild_id, canais_ids):
        super().__init__(timeout=180)
        self.usuario_id = usuario_id
        self.guild_id = guild_id
        self.canais_ids = canais_ids

    async def interaction_check(self, interaction):
        if interaction.user.id != self.usuario_id:
            await interaction.response.send_message('❌ Este painel pertence a outro usuário.', ephemeral=True)
            return False
        return True

    @discord.ui.button(label='CONFIRMAR EXCLUSÃO', style=discord.ButtonStyle.danger, emoji='🗑️')
    async def confirmar(self, interaction, button):
        await interaction.response.defer(ephemeral=True)
        if not usuario_autorizado(interaction):
            await interaction.edit_original_response(content='❌ Você não tem permissão.', view=None)
            return
        if not interaction.guild or interaction.guild.id != self.guild_id:
            await interaction.edit_original_response(content='❌ Servidor inválido.', view=None)
            return
        if limpeza['ativa']:
            await interaction.edit_original_response(content='⚠️ Já existe uma limpeza em andamento.', view=None)
            return
        try:
            canais = verificar_canais(interaction.guild, self.canais_ids)
        except ValueError as erro:
            await interaction.edit_original_response(content=f'❌ {erro}', view=None)
            return
        limpeza.update(ativa=True, parar=False, apagadas=0, canal='Preparando...', resultado='Limpeza iniciada.', usuario_id=interaction.user.id)
        self.clear_items()
        try:
            await interaction.edit_original_response(
                content='🧹 **LIMPEZA INICIADA!**\n\nO bot está apagando as mensagens.\nIsso inclui mensagens antigas.\n\nUse `/limpeza_status` para acompanhar.\nUse `/parar_limpeza` para interromper.',
                view=self
            )
        except Exception:
            limpeza['ativa'] = False
            limpeza['resultado'] = 'Não foi possível iniciar a limpeza.'
            logger.exception('Falha ao atualizar painel de confirmação')
            return
        limpeza['tarefa'] = asyncio.create_task(executar_limpeza(canais))

    @discord.ui.button(label='CANCELAR', style=discord.ButtonStyle.secondary, emoji='❌')
    async def cancelar(self, interaction, button):
        self.clear_items()
        await interaction.response.edit_message(content='✅ Operação cancelada. Nenhuma limpeza foi iniciada por este painel.', view=self)

class SelecionarCanais(discord.ui.ChannelSelect):
    def __init__(self, usuario_id, guild_id):
        super().__init__(placeholder='Selecione os canais para limpar', channel_types=[discord.ChannelType.text], min_values=1, max_values=10)
        self.usuario_id = usuario_id
        self.guild_id = guild_id

    async def callback(self, interaction):
        await interaction.response.defer(ephemeral=True)
        if interaction.user.id != self.usuario_id:
            await interaction.followup.send('❌ Este painel não pertence a você.', ephemeral=True)
            return
        if not usuario_autorizado(interaction):
            await interaction.followup.send('❌ Você não tem permissão.', ephemeral=True)
            return
        canais_ids = [canal.id for canal in self.values]
        nomes = '\n'.join(f'• <#{canal_id}>' for canal_id in canais_ids)
        await interaction.followup.send(
            '⚠️ **CONFIRMAÇÃO DE LIMPEZA**\n\n'
            f'**Canais selecionados:**\n{nomes}\n\n'
            '🗑️ Todas as mensagens acessíveis serão apagadas, inclusive as de mais de um ano.\n\n'
            '📌 Mensagens fixadas também serão apagadas.\n\n'
            '🚨 **ESSA AÇÃO É IRREVERSÍVEL!**\n\nDeseja realmente continuar?',
            view=ConfirmarLimpeza(self.usuario_id, self.guild_id, canais_ids), ephemeral=True
        )

class PainelLimpeza(discord.ui.View):
    def __init__(self, usuario_id, guild_id):
        super().__init__(timeout=180)
        self.add_item(SelecionarCanais(usuario_id, guild_id))

@bot.tree.command(name='limpar', description='Abre o painel de limpeza de mensagens')
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@app_commands.checks.has_permissions(manage_messages=True)
async def limpar(interaction: discord.Interaction):
    if limpeza['ativa']:
        await interaction.response.send_message('⚠️ Já existe uma limpeza em andamento.', ephemeral=True)
        return
    await interaction.response.send_message(
        '🧹 **ERROR 404 — PAINEL DE LIMPEZA**\n\nSelecione de 1 a 10 canais.\n\n'
        'O bot poderá apagar mensagens recentes e antigas.\n\n'
        '⚠️ Nenhuma mensagem será apagada antes da confirmação.',
        view=PainelLimpeza(interaction.user.id, interaction.guild.id), ephemeral=True
    )

@bot.tree.command(name='limpeza_status', description='Mostra o progresso da limpeza')
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@app_commands.checks.has_permissions(manage_messages=True)
async def limpeza_status(interaction: discord.Interaction):
    situacao = '🟢 Em andamento' if limpeza['ativa'] else '⚪ Parada'
    await interaction.response.send_message(
        '🧹 **STATUS DA LIMPEZA**\n\n'
        f"**Situação:** {situacao}\n**Canal:** {limpeza['canal']}\n"
        f"**Mensagens apagadas:** {limpeza['apagadas']}\n\n**Resultado:** {limpeza['resultado']}",
        ephemeral=True
    )

@bot.tree.command(name='parar_limpeza', description='Solicita a interrupção da limpeza')
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@app_commands.checks.has_permissions(manage_messages=True)
async def parar_limpeza(interaction: discord.Interaction):
    if not limpeza['ativa']:
        await interaction.response.send_message('Não existe limpeza em andamento.', ephemeral=True)
        return
    limpeza['parar'] = True
    await interaction.response.send_message(
        '🛑 Interrupção solicitada.\nO bot vai parar assim que possível.\nAs mensagens já apagadas não podem ser recuperadas.', ephemeral=True
    )

# =====================================
# RENDER
# =====================================

async def health(request):
    return web.Response(text='ERROR 404 Manager iniciado')

async def iniciar_web():
    app = web.Application()
    app.router.add_get('/', health)
    runner = web.AppRunner(app)
    await runner.setup()
    porta = int(os.environ.get('PORT', '10000'))
    site = web.TCPSite(runner, host='0.0.0.0', port=porta)
    await site.start()
    logger.info('Servidor HTTP iniciado na porta %s', porta)
    return runner

async def main():
    token = os.environ.get('DISCORD_TOKEN')
    if not token:
        raise RuntimeError('DISCORD_TOKEN não configurado.')
    runner = await iniciar_web()
    try:
        async with bot:
            await bot.login(token)
            await bot.tree.sync()
            logger.info('Comandos sincronizados.')
            await bot.connect()
    finally:
        await runner.cleanup()

if __name__ == '__main__':
    asyncio.run(main())
