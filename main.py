import os
import json
import asyncio
import logging
import sqlite3
import re
import unicodedata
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
        'cargos_relatorios': [],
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
    con.execute('CREATE TABLE IF NOT EXISTS vencedores (guild INTEGER, semana TEXT, usuario INTEGER, motivo TEXT, escolhido_por INTEGER, escolhido_em TEXT, PRIMARY KEY (guild, semana))')
    con.execute('CREATE TABLE IF NOT EXISTS atividade (guild INTEGER, usuario INTEGER, dia TEXT, mensagens INTEGER DEFAULT 0, voz_segundos INTEGER DEFAULT 0, PRIMARY KEY(guild, usuario, dia))')
    con.execute('CREATE TABLE IF NOT EXISTS ultima_atividade (guild INTEGER, usuario INTEGER, instante TEXT, tipo TEXT, PRIMARY KEY(guild, usuario))')
    con.commit()
    return con


def semana_atual():
    agora = datetime.now(TZ_BR)
    segunda = (agora - timedelta(days=agora.weekday())).date()
    return segunda.isoformat()


def intervalo_semana(chave):
    inicio = datetime.fromisoformat(chave).date()
    return f'{inicio:%d/%m/%Y} a {(inicio + timedelta(days=6)):%d/%m/%Y}'


def vencedor(guild_id, semana):
    with banco() as con:
        return con.execute('SELECT usuario, motivo, escolhido_por, escolhido_em FROM vencedores WHERE guild=? AND semana=?', (guild_id, semana)).fetchone()


def normalizar_cargo(nome):
    # Aceita emojis, acentos, hifens e espacos decorativos no nome do cargo.
    texto = unicodedata.normalize('NFKD', nome.casefold())
    texto = ''.join(letra for letra in texto if not unicodedata.combining(letra))
    texto = re.sub(r'[^a-z0-9]+', ' ', texto).strip()
    return texto


def pode_escolher(interaction):
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        return False
    if interaction.user.id == interaction.guild.owner_id:
        return True
    return any(normalizar_cargo(cargo.name) in ('lider', 'vice lider')
               for cargo in interaction.user.roles)


@bot.event
async def on_ready():
    logger.info('ERROR 404 Manager online: %s', bot.user)
    inicializar_voz()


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


# DESTAQUE SEMANAL - ESCOLHA MANUAL DA LIDERANCA

def embed_destaque(guild, semana, registro):
    embed = discord.Embed(title='🏆 ERROR 404 • DESTAQUE SEMANAL', color=discord.Color.gold())
    embed.description = '⛏️ Reconhecimento por contribuições no Minecraft e no Discord.\n👑 Escolha exclusiva da liderança.'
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
        raise ValueError('Canal do destaque não configurado. Use /configurar_destaque.')
    perms = canal.permissions_for(guild.me)
    if not (perms.view_channel and perms.read_message_history and perms.send_messages and perms.embed_links):
        raise ValueError('Faltam permissões para o bot no canal de destaque.')
    embed = embed_destaque(guild, semana_atual(), vencedor(guild.id, semana_atual()))
    mensagem = None
    mid = dados.get('destaque_mensagem')
    if mid:
        try:
            mensagem = await canal.fetch_message(int(mid))
        except discord.NotFound:
            logger.warning('Painel salvo %s não encontrado; buscando painel existente', mid)
    if mensagem is None:
        async for item in canal.history(limit=200):
            if item.author.id == bot.user.id and item.embeds and item.embeds[0].title == '🏆 ERROR 404 • DESTAQUE SEMANAL':
                mensagem = item
                break
    if mensagem:
        await mensagem.edit(embed=embed)
    else:
        mensagem = await canal.send(embed=embed)
    if dados.get('destaque_mensagem') != mensagem.id:
        dados['destaque_mensagem'] = mensagem.id
        try:
            salvar_config()
        except OSError:
            logger.exception('Painel publicado, mas ID não pôde ser salvo')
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
    if dados.get('destaque_canal') != canal.id:
        dados['destaque_mensagem'] = None
    dados['destaque_canal'] = canal.id
    try:
        salvar_config()
        await publicar_painel(interaction.guild)
    except (OSError, discord.HTTPException, ValueError) as erro:
        logger.exception('Erro ao configurar destaque')
        await interaction.followup.send(f'⚠️ Não foi possível publicar o painel: {erro}', ephemeral=True)
        return
    await interaction.followup.send(f'✅ Painel criado em {canal.mention}.', ephemeral=True)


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
    except (sqlite3.Error, OSError, discord.HTTPException, ValueError) as erro:
        logger.exception('Falha ao escolher destaque')
        await interaction.followup.send(f'⚠️ Vencedor pode ter sido salvo, mas o painel falhou: {str(erro)[:250]}', ephemeral=True)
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
    except (sqlite3.Error, OSError, discord.HTTPException, ValueError) as erro:
        logger.exception('Falha ao atualizar destaque')
        await interaction.followup.send(f'⚠️ Registro pode ter sido salvo, mas o painel falhou: {str(erro)[:250]}', ephemeral=True)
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


# MONITORAMENTO DE ATIVIDADE - sem leitura do conteúdo das mensagens
# Dados começam a ser coletados após a instalação. Render gratuito não possui disco persistente.
voz_ativa = {}  # (guild_id, user_id) -> (datetime UTC, canal_id)


def pode_relatorios(interaction):
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        return False
    if interaction.user.id == interaction.guild.owner_id:
        return True
    dados = config_servidor(interaction.guild.id)
    ids = dados.get('cargos_relatorios') or []
    if ids:
        return any(cargo.id in ids for cargo in interaction.user.roles)
    return any(normalizar_cargo(cargo.name) in ('lider', 'vice lider', 'braco direito') for cargo in interaction.user.roles)


async def validar_relatorio(interaction):
    if pode_relatorios(interaction):
        return True
    await interaction.response.send_message('🔒 Relatórios exclusivos de Líder, Vice Líder e Braço Direito.', ephemeral=True)
    return False


def registrar_atividade(gid, uid, tipo, instante=None, segundos=0):
    instante = instante or datetime.now(timezone.utc)
    dia = instante.astimezone(TZ_BR).date().isoformat()
    with banco() as con:
        if tipo == 'mensagem':
            con.execute('INSERT INTO atividade(guild,usuario,dia,mensagens) VALUES (?,?,?,1) ON CONFLICT(guild,usuario,dia) DO UPDATE SET mensagens=mensagens+1', (gid, uid, dia))
        if segundos > 0:
            con.execute('INSERT INTO atividade(guild,usuario,dia,voz_segundos) VALUES (?,?,?,?) ON CONFLICT(guild,usuario,dia) DO UPDATE SET voz_segundos=voz_segundos+excluded.voz_segundos', (gid, uid, dia, segundos))
        con.execute('INSERT INTO ultima_atividade(guild,usuario,instante,tipo) VALUES (?,?,?,?) ON CONFLICT(guild,usuario) DO UPDATE SET instante=excluded.instante,tipo=excluded.tipo', (gid, uid, instante.isoformat(), tipo))


def finalizar_voz(gid, uid):
    inicio = voz_ativa.pop((gid, uid), None)
    if inicio is None:
        return
    agora = datetime.now(timezone.utc)
    inicio_dt = inicio
    # Divide o tempo entre os dias no fuso de Brasília, para relatórios corretos.
    with banco() as con:
        while inicio_dt < agora:
            dia_local = inicio_dt.astimezone(TZ_BR).date()
            proxima_meia_noite = datetime.combine(dia_local + timedelta(days=1), datetime.min.time(), TZ_BR).astimezone(timezone.utc)
            fim = min(agora, proxima_meia_noite)
            segundos = max(0, int((fim - inicio_dt).total_seconds()))
            if segundos:
                con.execute('INSERT INTO atividade(guild,usuario,dia,voz_segundos) VALUES (?,?,?,?) ON CONFLICT(guild,usuario,dia) DO UPDATE SET voz_segundos=voz_segundos+excluded.voz_segundos', (gid, uid, dia_local.isoformat(), segundos))
            inicio_dt = fim
        con.execute('INSERT INTO ultima_atividade(guild,usuario,instante,tipo) VALUES (?,?,?,?) ON CONFLICT(guild,usuario) DO UPDATE SET instante=excluded.instante,tipo=excluded.tipo', (gid, uid, agora.isoformat(), 'voz'))


@bot.event
async def on_message(message: discord.Message):
    if message.guild and not message.author.bot:
        try:
            registrar_atividade(message.guild.id, message.author.id, 'mensagem')
        except sqlite3.Error:
            logger.exception('Falha ao registrar mensagem')
    await bot.process_commands(message)


@bot.event
async def on_voice_state_update(member, before, after):
    if member.bot:
        return
    chave = (member.guild.id, member.id)
    try:
        if before.channel is not None and (after.channel is None or after.channel.id != before.channel.id):
            finalizar_voz(*chave)
        if after.channel is not None and chave not in voz_ativa:
            voz_ativa[chave] = datetime.now(timezone.utc)
            registrar_atividade(member.guild.id, member.id, 'voz')
    except sqlite3.Error:
        logger.exception('Falha ao registrar voz')


def inicializar_voz():
    agora = datetime.now(timezone.utc)
    for guild in bot.guilds:
        for canal in guild.voice_channels:
            for member in canal.members:
                if not member.bot:
                    voz_ativa.setdefault((guild.id, member.id), agora)
        for canal in guild.stage_channels:
            for member in canal.members:
                if not member.bot:
                    voz_ativa.setdefault((guild.id, member.id), agora)


def tempo_legivel(segundos):
    minutos = max(0, int(segundos)) // 60
    return f'{minutos // 60}h {minutos % 60:02d}min'


def atividade_periodo(gid, uid, dias):
    inicio = (datetime.now(TZ_BR).date() - timedelta(days=dias-1)).isoformat()
    with banco() as con:
        mensagens, segundos = con.execute('SELECT COALESCE(SUM(mensagens),0), COALESCE(SUM(voz_segundos),0) FROM atividade WHERE guild=? AND usuario=? AND dia>=?', (gid, uid, inicio)).fetchone()
        ultima = con.execute('SELECT instante,tipo FROM ultima_atividade WHERE guild=? AND usuario=?', (gid, uid)).fetchone()
    agora = datetime.now(timezone.utc)
    if (gid, uid) in voz_ativa:
        segundos += max(0, int((agora - max(voz_ativa[(gid, uid)], datetime.combine(datetime.fromisoformat(inicio).date(), datetime.min.time(), TZ_BR).astimezone(timezone.utc))).total_seconds()))
    return mensagens, segundos, ultima


def formatar_ultima(ultima):
    if not ultima:
        return 'Nenhuma atividade registrada'
    instante = datetime.fromisoformat(ultima[0])
    return f'<t:{int(instante.timestamp())}:R> ({"mensagem" if ultima[1] == "mensagem" else "voz"})'


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.checks.has_permissions(manage_guild=True)
@bot.tree.command(name='configurar_relatorios', description='Define os três cargos autorizados aos relatórios')
async def configurar_relatorios(interaction: discord.Interaction, lider: discord.Role, vice_lider: discord.Role, braco_direito: discord.Role):
    config_servidor(interaction.guild.id)['cargos_relatorios'] = [lider.id, vice_lider.id, braco_direito.id]
    try:
        salvar_config()
    except OSError:
        logger.exception('Não foi possível salvar cargos de relatórios')
        await interaction.response.send_message('⚠️ Não foi possível salvar os cargos.', ephemeral=True)
        return
    await interaction.response.send_message('✅ Acesso configurado para os três cargos selecionados.', ephemeral=True)


@bot.tree.command(name='atividade', description='Consulta a atividade de um integrante')
@app_commands.guild_only()
async def atividade(interaction: discord.Interaction, membro: discord.Member, dias: app_commands.Range[int, 1, 90] = 7):
    if not await validar_relatorio(interaction):
        return
    msgs, seg, ultima = atividade_periodo(interaction.guild.id, membro.id, dias)
    embed = discord.Embed(title='📊 ERROR 404 • Atividade individual', color=discord.Color.blurple())
    embed.add_field(name='👤 Integrante', value=membro.mention, inline=False)
    embed.add_field(name=f'💬 Mensagens ({dias} dias)', value=str(msgs))
    embed.add_field(name='🎧 Tempo em call', value=tempo_legivel(seg))
    embed.add_field(name='🕒 Última atividade', value=formatar_ultima(ultima), inline=False)
    embed.add_field(name='📅 Entrada no servidor', value=f'<t:{int(membro.joined_at.timestamp())}:D>' if membro.joined_at else 'Não disponível', inline=False)
    embed.set_footer(text='Dados coletados a partir da ativação do monitoramento.')
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name='ranking_atividade', description='Ranking de participação em mensagens e calls')
@app_commands.guild_only()
async def ranking_atividade(interaction: discord.Interaction, dias: app_commands.Range[int, 1, 90] = 7):
    if not await validar_relatorio(interaction):
        return
    inicio = (datetime.now(TZ_BR).date() - timedelta(days=dias-1)).isoformat()
    with banco() as con:
        rows = con.execute('SELECT usuario,SUM(mensagens),SUM(voz_segundos) FROM atividade WHERE guild=? AND dia>=? GROUP BY usuario', (interaction.guild.id, inicio)).fetchall()
    itens = []
    for uid, msgs, seg in rows:
        membro = interaction.guild.get_member(uid)
        if membro and not membro.bot:
            seg += max(0, int((datetime.now(timezone.utc)-voz_ativa[(interaction.guild.id, uid)]).total_seconds())) if (interaction.guild.id, uid) in voz_ativa else 0
            itens.append((membro, msgs, seg))
    itens.sort(key=lambda x: (x[1], x[2]), reverse=True)
    linhas = [f'**{i}.** {discord.utils.escape_markdown(m.display_name)} — 💬 {msgs} | 🎧 {tempo_legivel(seg)}' for i,(m,msgs,seg) in enumerate(itens[:15], 1)]
    await interaction.response.send_message(f'🏆 **ATIVIDADE — ÚLTIMOS {dias} DIAS**\n\n' + ('\n'.join(linhas) if linhas else 'Sem atividade registrada.'), ephemeral=True)


@bot.tree.command(name='atividade_geral', description='Resumo de mensagens e chamadas do clã')
@app_commands.guild_only()
async def atividade_geral(interaction: discord.Interaction, dias: app_commands.Range[int, 1, 90] = 7):
    if not await validar_relatorio(interaction):
        return
    inicio = (datetime.now(TZ_BR).date() - timedelta(days=dias-1)).isoformat()
    with banco() as con:
        msgs, seg, membros = con.execute('SELECT COALESCE(SUM(mensagens),0),COALESCE(SUM(voz_segundos),0),COUNT(DISTINCT usuario) FROM atividade WHERE guild=? AND dia>=?', (interaction.guild.id, inicio)).fetchone()
    seg += sum(max(0, int((datetime.now(timezone.utc)-inicio_voz).total_seconds())) for (gid,uid),inicio_voz in voz_ativa.items() if gid == interaction.guild.id)
    await interaction.response.send_message(f'📊 **ERROR 404 — ÚLTIMOS {dias} DIAS**\n💬 Mensagens: **{msgs}**\n🎧 Tempo total em calls: **{tempo_legivel(seg)}**\n👥 Integrantes com atividade registrada: **{membros}**', ephemeral=True)


@bot.tree.command(name='relatorio_semanal', description='Resumo de atividade dos últimos sete dias')
@app_commands.guild_only()
async def relatorio_semanal(interaction: discord.Interaction):
    await atividade_geral.callback(interaction, 7)


@bot.tree.command(name='inativos', description='Lista membros sem atividade registrada nos últimos dias')
@app_commands.guild_only()
async def inativos(interaction: discord.Interaction, dias: app_commands.Range[int, 1, 90] = 7):
    if not await validar_relatorio(interaction):
        return
    limite = datetime.now(timezone.utc) - timedelta(days=dias)
    with banco() as con:
        ultimas = dict(con.execute('SELECT usuario,instante FROM ultima_atividade WHERE guild=?', (interaction.guild.id,)).fetchall())
    membros = []
    for membro in interaction.guild.members:
        if membro.bot:
            continue
        if (interaction.guild.id, membro.id) in voz_ativa:
            continue
        valor = ultimas.get(membro.id)
        if valor is None:
            membros.append(f'• {discord.utils.escape_markdown(membro.display_name)} — sem registro')
        elif datetime.fromisoformat(valor) < limite:
            membros.append(f'• {discord.utils.escape_markdown(membro.display_name)} — {formatar_ultima((valor,"atividade"))}')
    cabecalho = f'💤 **SEM ATIVIDADE REGISTRADA HÁ {dias} DIAS**\n\n'
    resposta = cabecalho + ('\n'.join(membros[:25]) if membros else 'Nenhum integrante identificado.')
    if len(membros) > 25:
        resposta += f'\n... e mais {len(membros)-25} integrantes.'
    await interaction.response.send_message(resposta[:1950], ephemeral=True)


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
