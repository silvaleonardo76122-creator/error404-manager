import os
import json
import asyncio
import logging
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import discord
from discord.ext import commands
from discord import app_commands
from aiohttp import web

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger('error404')
intents = discord.Intents.default()
intents.members = True
intents.message_content = False  # Contamos mensagens, sem ler o conteúdo.
intents.voice_states = True
bot = commands.Bot(command_prefix='!', intents=intents)
CONFIG_FILE = Path('boas_vindas_config.json')
DB_FILE = Path('destaques404.sqlite3')
TZ_BR = timezone(timedelta(hours=-3))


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
    dados = config.setdefault(str(guild_id), {})
    padroes = {
        'boas_vindas_canal': None,
        'despedidas_canal': None,
        'boas_vindas_texto': 'Bem-vindo(a) ao **ERROR 404**, {membro}! ⚔️\nVocê é o membro número **{total}**. Prepare-se para fazer história com o clã!',
        'despedidas_texto': '**{nome}** saiu do **ERROR 404**. 🛡️\nAgora somos **{total}** integrantes.',
        'destaque_canal': None,
        'destaque_mensagem': None,
    }
    for chave, valor in padroes.items():
        dados.setdefault(chave, valor)
    return dados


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


# Banco local: persistente apenas enquanto o disco do serviço existir.
def banco():
    con = sqlite3.connect(DB_FILE, timeout=15)
    con.execute('PRAGMA busy_timeout=15000')
    con.execute('CREATE TABLE IF NOT EXISTS atividade (guild INTEGER, usuario INTEGER, semana TEXT, mensagens INTEGER DEFAULT 0, voz_segundos INTEGER DEFAULT 0, PRIMARY KEY (guild, usuario, semana))')
    con.execute('CREATE TABLE IF NOT EXISTS vencedores (guild INTEGER, semana TEXT, usuario INTEGER, motivo TEXT, escolhido_por INTEGER, escolhido_em TEXT, PRIMARY KEY (guild, semana))')
    con.commit()
    return con


def semana_atual():
    agora = datetime.now(TZ_BR)
    segunda = (agora - timedelta(days=agora.weekday())).date()
    return segunda.isoformat()


def intervalo_semana(chave):
    inicio = datetime.fromisoformat(chave).date()
    return f'{inicio:%d/%m/%Y} a {(inicio + timedelta(days=6)):%d/%m/%Y}'


def registrar_atividade(guild_id, usuario_id, semana, mensagens=0, voz_segundos=0):
    with banco() as con:
        con.execute('INSERT INTO atividade (guild, usuario, semana, mensagens, voz_segundos) VALUES (?, ?, ?, ?, ?) ON CONFLICT(guild, usuario, semana) DO UPDATE SET mensagens=mensagens+excluded.mensagens, voz_segundos=voz_segundos+excluded.voz_segundos', (guild_id, usuario_id, semana, mensagens, voz_segundos))


def ranking(guild_id, semana):
    with banco() as con:
        return con.execute('SELECT usuario, mensagens, voz_segundos FROM atividade WHERE guild=? AND semana=? ORDER BY (mensagens + voz_segundos/300.0) DESC LIMIT 30', (guild_id, semana)).fetchall()


def vencedor(guild_id, semana):
    with banco() as con:
        return con.execute('SELECT usuario, motivo, escolhido_por, escolhido_em FROM vencedores WHERE guild=? AND semana=?', (guild_id, semana)).fetchone()


def pode_escolher(interaction):
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        return False
    if interaction.user.id == interaction.guild.owner_id or interaction.user.guild_permissions.administrator:
        return True
    return any(cargo.name.casefold() in ('líder', 'lider', 'vice-líder', 'vice-lider') for cargo in interaction.user.roles)


ultima_mensagem = {}  # Uma mensagem pontuada por usuário a cada 60 segundos.
entrada_voz = {}


@bot.event
async def on_ready():
    logger.info('ERROR 404 Manager online: %s', bot.user)
    # Recomeça a contagem de voz para quem já estiver conectado após reinício.
    agora = time.monotonic()
    for guild in bot.guilds:
        for canal in guild.voice_channels:
            for membro in canal.members:
                if not membro.bot:
                    entrada_voz[(guild.id, membro.id)] = (agora, semana_atual())


@bot.event
async def on_message(message: discord.Message):
    if message.guild and not message.author.bot and isinstance(message.channel, discord.TextChannel):
        chave = (message.guild.id, message.author.id)
        agora = time.monotonic()
        if agora - ultima_mensagem.get(chave, -100000) >= 60:
            ultima_mensagem[chave] = agora
            try:
                registrar_atividade(message.guild.id, message.author.id, semana_atual(), mensagens=1)
            except sqlite3.Error:
                logger.exception('Falha ao registrar mensagem')
    await bot.process_commands(message)


@bot.event
async def on_voice_state_update(member, before, after):
    if member.bot or before.channel == after.channel:
        return
    chave = (member.guild.id, member.id)
    agora = time.monotonic()
    anterior = entrada_voz.pop(chave, None)
    if anterior:
        inicio, semana = anterior
        segundos = max(0, int(agora - inicio))
        if segundos:
            try:
                registrar_atividade(member.guild.id, member.id, semana, voz_segundos=segundos)
            except sqlite3.Error:
                logger.exception('Falha ao registrar voz')
    if after.channel is not None:
        entrada_voz[chave] = (agora, semana_atual())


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
        await canal.send(formatar_mensagem(dados['boas_vindas_texto'], member, mencionar=True), allowed_mentions=discord.AllowedMentions(users=[member], roles=False, everyone=False))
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
        await canal.send(formatar_mensagem(dados['despedidas_texto'], member), allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        logger.exception('Erro ao enviar despedida no servidor %s', member.guild.id)


@bot.tree.command(name='status', description='Verifica se o bot está online')
async def status(interaction: discord.Interaction):
    await interaction.response.send_message('✅ ERROR 404 Manager está online!', ephemeral=True)


# CONFIGURACAO DE ENTRADA E SAIDA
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
        await canal.send('🧪 **TESTE DE BOAS-VINDAS**\n' + formatar_mensagem(dados['boas_vindas_texto'], interaction.user), allowed_mentions=discord.AllowedMentions.none())
        await interaction.followup.send(f'✅ Teste enviado em {canal.mention}.', ephemeral=True)
    except discord.HTTPException:
        logger.exception('Falha no teste de boas-vindas')
        await interaction.followup.send('❌ Não consegui enviar. Verifique as permissões do bot nesse canal.', ephemeral=True)


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.checks.has_permissions(manage_guild=True)
@bot.tree.command(name='desativar_avisos', description='Desativa avisos de entrada ou saída')
@app_commands.choices(tipo=[app_commands.Choice(name='Boas-vindas', value='entrada'), app_commands.Choice(name='Despedidas', value='saida'), app_commands.Choice(name='Ambos', value='ambos')])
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


# LIMPEZA - MANTIDA
limpeza = {'ativa': False, 'parar': False, 'apagadas': 0, 'canal': 'Nenhum', 'resultado': 'Nenhuma limpeza iniciada.', 'usuario_id': None, 'tarefa': None}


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
            await interaction.edit_original_response(content='🧹 **LIMPEZA INICIADA!**\n\nO bot está apagando as mensagens.\nIsso inclui mensagens antigas.\n\nUse `/limpeza_status` para acompanhar.\nUse `/parar_limpeza` para interromper.', view=self)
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
        await interaction.followup.send('⚠️ **CONFIRMAÇÃO DE LIMPEZA**\n\n' f'**Canais selecionados:**\n{nomes}\n\n' '🗑️ Todas as mensagens acessíveis serão apagadas, inclusive as de mais de um ano.\n\n' '📌 Mensagens fixadas também serão apagadas.\n\n' '🚨 **ESSA AÇÃO É IRREVERSÍVEL!**\n\nDeseja realmente continuar?', view=ConfirmarLimpeza(self.usuario_id, self.guild_id, canais_ids), ephemeral=True)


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
    await interaction.response.send_message('🧹 **ERROR 404 — PAINEL DE LIMPEZA**\n\nSelecione de 1 a 10 canais.\n\nO bot poderá apagar mensagens recentes e antigas.\n\n⚠️ Nenhuma mensagem será apagada antes da confirmação.', view=PainelLimpeza(interaction.user.id, interaction.guild.id), ephemeral=True)


@bot.tree.command(name='limpeza_status', description='Mostra o progresso da limpeza')
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@app_commands.checks.has_permissions(manage_messages=True)
async def limpeza_status(interaction: discord.Interaction):
    situacao = '🟢 Em andamento' if limpeza['ativa'] else '⚪ Parada'
    await interaction.response.send_message('🧹 **STATUS DA LIMPEZA**\n\n' f"**Situação:** {situacao}\n**Canal:** {limpeza['canal']}\n" f"**Mensagens apagadas:** {limpeza['apagadas']}\n\n**Resultado:** {limpeza['resultado']}", ephemeral=True)


@bot.tree.command(name='parar_limpeza', description='Solicita a interrupção da limpeza')
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@app_commands.checks.has_permissions(manage_messages=True)
async def parar_limpeza(interaction: discord.Interaction):
    if not limpeza['ativa']:
        await interaction.response.send_message('Não existe limpeza em andamento.', ephemeral=True)
        return
    limpeza['parar'] = True
    await interaction.response.send_message('🛑 Interrupção solicitada.\nO bot vai parar assim que possível.\nAs mensagens já apagadas não podem ser recuperadas.', ephemeral=True)


# DESTAQUE SEMANAL MISTO

def embed_destaque(guild, semana, registro):
    embed = discord.Embed(title='🏆 ERROR 404 • DESTAQUE SEMANAL', color=discord.Color.gold())
    embed.description = '⚔️ **RESPEITO • UNIÃO • LEALDADE**'
    embed.add_field(name='📅 Semana', value=intervalo_semana(semana), inline=False)
    if registro:
        usuario, motivo, escolhido_por, escolhido_em = registro
        membro = guild.get_member(usuario)
        nome = discord.utils.escape_markdown(membro.display_name) if membro else f'ID {usuario}'
        embed.add_field(name='👑 Integrante destaque', value=nome, inline=False)
        embed.add_field(name='🌟 Conquista', value=discord.utils.escape_mentions(motivo), inline=False)
        embed.add_field(name='🛡️ Escolhido pela liderança', value=f'<@{escolhido_por}>', inline=False)
        if membro:
            embed.set_thumbnail(url=membro.display_avatar.url)
    else:
        embed.add_field(name='👑 Integrante destaque', value='Aguardando escolha da liderança', inline=False)
        embed.add_field(name='🌟 Conquista', value='A definir', inline=False)
    embed.set_footer(text='ERROR 404 • Mais que um clã, uma equipe!')
    return embed


async def publicar_painel(guild):
    dados = config_servidor(guild.id)
    canal = guild.get_channel(dados.get('destaque_canal') or 0)
    if not isinstance(canal, discord.TextChannel):
        raise ValueError('Configure o canal com /configurar_destaque.')
    semana = semana_atual()
    embed = embed_destaque(guild, semana, vencedor(guild.id, semana))
    mensagem_id = dados.get('destaque_mensagem')
    if mensagem_id:
        try:
            mensagem = await canal.fetch_message(mensagem_id)
            await mensagem.edit(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            return mensagem
        except discord.NotFound:
            pass
    mensagem = await canal.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    dados['destaque_mensagem'] = mensagem.id
    salvar_config()
    return mensagem


@bot.tree.command(name='configurar_destaque', description='Define o canal do painel de destaque semanal')
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.checks.has_permissions(manage_guild=True)
async def configurar_destaque(interaction: discord.Interaction, canal: discord.TextChannel):
    await interaction.response.defer(ephemeral=True)
    bot_membro = interaction.guild.me
    permissoes = canal.permissions_for(bot_membro)
    if not (permissoes.view_channel and permissoes.send_messages and permissoes.embed_links and permissoes.read_message_history):
        await interaction.followup.send('❌ O bot precisa ver, enviar mensagens, incorporar links e ler histórico nesse canal.', ephemeral=True)
        return
    dados = config_servidor(interaction.guild.id)
    dados['destaque_canal'] = canal.id
    dados['destaque_mensagem'] = None
    try:
        salvar_config()
        await publicar_painel(interaction.guild)
    except (OSError, discord.HTTPException, ValueError) as erro:
        logger.exception('Erro ao configurar destaque')
        await interaction.followup.send(f'⚠️ Não foi possível publicar o painel: {erro}', ephemeral=True)
        return
    await interaction.followup.send(f'✅ Painel criado em {canal.mention}.', ephemeral=True)


@bot.tree.command(name='sugestoes_destaque', description='Mostra os cinco candidatos mais ativos nesta semana')
@app_commands.guild_only()
async def sugestoes_destaque(interaction: discord.Interaction):
    if not pode_escolher(interaction):
        await interaction.response.send_message('❌ Apenas Líder e Vice-Líder podem consultar estas sugestões.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    semana = semana_atual()
    linhas = []
    for usuario, mensagens, voz in ranking(interaction.guild.id, semana):
        membro = interaction.guild.get_member(usuario)
        if not membro or membro.bot:
            continue
        # Os dados são sugestões, não um julgamento de qualidade.
        linhas.append(f'**{len(linhas)+1}. {discord.utils.escape_markdown(membro.display_name)}** — {mensagens} mensagens válidas · {voz // 60} min de voz · {mensagens + voz // 300} pontos')
        if len(linhas) == 5:
            break
    texto = '\n'.join(linhas) if linhas else 'Ainda não há atividade registrada nesta semana.'
    await interaction.followup.send(f'🏆 **SUGESTÕES • {intervalo_semana(semana)}**\n\n{texto}\n\n📌 A liderança decide o vencedor; pontuação não concede prêmio automaticamente.', ephemeral=True)


@bot.tree.command(name='ranking_semanal', description='Consulta o ranking de participação desta semana')
@app_commands.guild_only()
async def ranking_semanal(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    linhas = []
    for usuario, mensagens, voz in ranking(interaction.guild.id, semana_atual()):
        membro = interaction.guild.get_member(usuario)
        if membro and not membro.bot:
            linhas.append(f'{len(linhas)+1}. {discord.utils.escape_markdown(membro.display_name)} — {mensagens + voz // 300} pontos')
        if len(linhas) >= 10:
            break
    await interaction.followup.send('📊 **RANKING SEMANAL**\n' + ('\n'.join(linhas) if linhas else 'Sem registros nesta semana.'), ephemeral=True)


@bot.tree.command(name='escolher_destaque', description='Liderança escolhe o destaque da semana')
@app_commands.guild_only()
@app_commands.describe(membro='Integrante escolhido', motivo='Conquista ou contribuição que merece reconhecimento')
async def escolher_destaque(interaction: discord.Interaction, membro: discord.Member, motivo: app_commands.Range[str, 5, 400]):
    if not pode_escolher(interaction):
        await interaction.response.send_message('❌ Apenas Líder e Vice-Líder podem escolher o destaque.', ephemeral=True)
        return
    if membro.bot:
        await interaction.response.send_message('❌ Bots não podem receber o destaque.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    semana = semana_atual()
    if vencedor(interaction.guild.id, semana):
        await interaction.followup.send('⚠️ Já existe um destaque nesta semana. Use `/atualizar_destaque` para corrigir.', ephemeral=True)
        return
    try:
        with banco() as con:
            con.execute('INSERT INTO vencedores (guild, semana, usuario, motivo, escolhido_por, escolhido_em) VALUES (?, ?, ?, ?, ?, ?)', (interaction.guild.id, semana, membro.id, motivo, interaction.user.id, datetime.now(timezone.utc).isoformat()))
        await publicar_painel(interaction.guild)
    except (sqlite3.Error, OSError, discord.HTTPException, ValueError):
        logger.exception('Falha ao escolher destaque')
        await interaction.followup.send('⚠️ Não foi possível concluir a publicação. Confira o canal e tente novamente.', ephemeral=True)
        return
    await interaction.followup.send(f'🏆 {membro.mention} foi escolhido(a) como destaque da semana!', ephemeral=True)


@bot.tree.command(name='atualizar_destaque', description='Corrige o destaque da semana atual')
@app_commands.guild_only()
@app_commands.describe(membro='Integrante escolhido', motivo='Motivo do reconhecimento')
async def atualizar_destaque(interaction: discord.Interaction, membro: discord.Member, motivo: app_commands.Range[str, 5, 400]):
    if not pode_escolher(interaction):
        await interaction.response.send_message('❌ Apenas Líder e Vice-Líder podem atualizar o destaque.', ephemeral=True)
        return
    if membro.bot:
        await interaction.response.send_message('❌ Bots não podem receber o destaque.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    semana = semana_atual()
    try:
        with banco() as con:
            con.execute('INSERT INTO vencedores (guild, semana, usuario, motivo, escolhido_por, escolhido_em) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(guild, semana) DO UPDATE SET usuario=excluded.usuario, motivo=excluded.motivo, escolhido_por=excluded.escolhido_por, escolhido_em=excluded.escolhido_em', (interaction.guild.id, semana, membro.id, motivo, interaction.user.id, datetime.now(timezone.utc).isoformat()))
        await publicar_painel(interaction.guild)
    except (sqlite3.Error, OSError, discord.HTTPException, ValueError):
        logger.exception('Falha ao atualizar destaque')
        await interaction.followup.send('⚠️ Não foi possível concluir a atualização. Confira o canal e tente novamente.', ephemeral=True)
        return
    await interaction.followup.send(f'✅ Destaque atualizado para {membro.mention}.', ephemeral=True)


@bot.tree.command(name='ver_destaque', description='Mostra o destaque da semana atual')
@app_commands.guild_only()
async def ver_destaque(interaction: discord.Interaction):
    semana = semana_atual()
    await interaction.response.send_message(embed=embed_destaque(interaction.guild, semana, vencedor(interaction.guild.id, semana)), ephemeral=True)


@bot.tree.command(name='historico_destaques', description='Mostra os últimos destaques semanais')
@app_commands.guild_only()
async def historico_destaques(interaction: discord.Interaction):
    with banco() as con:
        registros = con.execute('SELECT semana, usuario, motivo FROM vencedores WHERE guild=? ORDER BY semana DESC LIMIT 10', (interaction.guild.id,)).fetchall()
    if not registros:
        await interaction.response.send_message('📜 Nenhum destaque registrado ainda.', ephemeral=True)
        return
    linhas = []
    for semana, usuario, motivo in registros:
        membro = interaction.guild.get_member(usuario)
        nome = discord.utils.escape_markdown(membro.display_name) if membro else f'ID {usuario}'
        linhas.append(f'🏆 **{intervalo_semana(semana)}** — {nome}\n{discord.utils.escape_mentions(motivo[:140])}')
    await interaction.response.send_message('📜 **HISTÓRICO DE DESTAQUES**\n\n' + '\n\n'.join(linhas), ephemeral=True)


# RENDER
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
    with banco():
        pass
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
