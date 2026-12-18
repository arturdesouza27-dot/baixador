"""Receitas: vários passos seguidos com um clique só (ex.: converter → diminuir → comprimir).
Pasta vigiada: o que cair numa pasta passa sozinho por uma receita."""
import os
import shutil
import tempfile
import threading
import time

IMG, VID, AUD = {"imagem"}, {"video"}, {"audio"}
DOCS = {"pdf", "documento", "planilha", "apresentacao", "ebook"}

# id: (nome, tipos aceitos, ("conv", ext) ou (ferramenta, opções))
PASSOS = {
    "conv_jpg": ("Converter para JPG", IMG, ("conv", "jpg")),
    "conv_png": ("Converter para PNG", IMG, ("conv", "png")),
    "conv_webp": ("Converter para WEBP", IMG, ("conv", "webp")),
    "conv_pdf": ("Imagem para PDF", IMG, ("conv", "pdf")),
    "menor_1920": ("Diminuir imagem (1920 px)", IMG, ("f_imagens_menores", {"lado": "1920", "formato": "igual", "qualidade": 85})),
    "menor_1280": ("Diminuir imagem (1280 px)", IMG, ("f_imagens_menores", {"lado": "1280", "formato": "igual", "qualidade": 85})),
    "menor_800": ("Diminuir imagem (800 px)", IMG, ("f_imagens_menores", {"lado": "800", "formato": "igual", "qualidade": 85})),
    "fundo": ("Tirar o fundo (PNG)", IMG, ("f_fundo", {"fundo": "transparente"})),
    "conv_mp4": ("Converter para MP4", VID, ("conv", "mp4")),
    "conv_mp3": ("Tirar o áudio em MP3", VID | AUD, ("conv", "mp3")),
    "vertical": ("Vídeo em pé 9:16 (Reels, TikTok)", VID, ("f_formato_video", {"formato": "9:16", "modo": "seguir", "seguir_o": "auto", "zoom": 100, "tamanho": "rede"})),
    "quadrado": ("Vídeo quadrado 1:1 (sem cortar)", VID, ("f_formato_video", {"formato": "1:1", "modo": "fundo", "tamanho": "rede"})),
    "gif": ("Vídeo para GIF", VID, ("f_gif", {"largura": "480", "fps": "15"})),
    "legendar": ("Legenda automática no vídeo", VID, ("f_legendar", {"estilo": "reels", "saida": "video", "idioma": "auto", "qualidade": "bom", "posicao": "baixo", "cor": "#ffd60a"})),
    "transcrever": ("Transcrever em texto", VID | AUD, ("f_transcrever", {})),
    "comprimir": ("Comprimir (deixar leve)", IMG | VID | AUD | DOCS, ("f_comprimir", {"nivel": "medio", "alvo": 0})),
    "comprimir_15": ("Vídeo até 15 MB (WhatsApp)", VID, ("f_comprimir", {"nivel": "medio", "alvo": 15})),
}

PRONTAS = [
    {"id": "p_fotos_mandar", "nome": "Fotos para mandar", "passos": ["conv_jpg", "menor_1920", "comprimir"]},
    {"id": "p_fotos_site", "nome": "Fotos para site", "passos": ["menor_1920", "conv_webp"]},
    {"id": "p_reels", "nome": "Vídeo para Reels", "passos": ["vertical", "comprimir"]},
    {"id": "p_whats", "nome": "Vídeo para WhatsApp", "passos": ["comprimir_15"]},
    {"id": "p_mp3", "nome": "Só o áudio (MP3)", "passos": ["conv_mp3"]},
    {"id": "p_pdf", "nome": "Imagens em PDF leve", "passos": ["conv_pdf", "comprimir"]},
]


class ErroReceita(Exception):
    pass


def catalogo():
    return {"passos": [{"id": k, "nome": v[0], "aceita": sorted(v[1])} for k, v in PASSOS.items()], "prontas": PRONTAS}


def _passo(pid, arquivo, pasta, progresso, cancelado):
    import conversor
    nome, aceita, (ferr, op) = PASSOS[pid]
    if ferr == "conv":
        return conversor.converter(arquivo, op, pasta, lambda t, p=None: progresso(t, p), cancelado)
    import ferramentas_extra
    r = ferramentas_extra.executar(ferr, [arquivo], dict(op), pasta, progresso, cancelado)
    return list(r.get("criados") or [])


def rodar(arquivos, passos, destino="", progresso=None, cancelado=None):
    """Passa cada arquivo por todos os passos. Os arquivos do meio ficam numa pasta temporária;
    só o resultado final vai para o destino (ou para a pasta do original). O original não muda."""
    import conversor
    progresso = progresso or (lambda *a, **k: None)
    cancelado = cancelado or (lambda: False)
    passos = [p for p in passos or [] if p in PASSOS]
    if not passos:
        raise ErroReceita("A receita não tem nenhum passo.")
    tmp = tempfile.mkdtemp(prefix="baixador-receita-")
    criados, pulados, notas = [], [], []
    try:
        for n, original in enumerate(arquivos):
            atuais, feitos = [original], 0
            for k, pid in enumerate(passos):
                if cancelado():
                    raise ErroReceita("Parou.")
                nome, aceita, _ = PASSOS[pid]
                proximos = []
                for a in atuais:
                    if (conversor.tipo_de(a) or "") not in aceita:
                        proximos.append(a)          # esse passo não serve para esse arquivo: segue igual
                        continue
                    progresso(f"{os.path.basename(original)}: {nome} ({k + 1} de {len(passos)})",
                              round((n + k / len(passos)) * 100 / len(arquivos)))
                    pasta = os.path.join(tmp, f"{n}-{k}")
                    os.makedirs(pasta, exist_ok=True)
                    try:
                        saida = [s for s in _passo(pid, a, pasta, lambda t, p=None: progresso(t, None), cancelado) if os.path.isfile(s)]
                    except Exception as e:  # noqa: BLE001
                        if cancelado():
                            raise ErroReceita("Parou.") from e
                        notas.append(f"“{nome}” não mudou {os.path.basename(original)}")
                        saida = []
                    proximos += saida or [a]
                    feitos += 1 if saida else 0
                atuais = proximos or atuais
            if not feitos:
                pulados.append(os.path.basename(original))
                continue
            pasta_final = destino or os.path.dirname(os.path.abspath(original))
            os.makedirs(pasta_final, exist_ok=True)
            for a in atuais:
                if os.path.abspath(a) == os.path.abspath(original):
                    continue
                ext = os.path.splitext(a)[1]
                base = os.path.splitext(os.path.basename(original))[0]
                if os.path.splitext(os.path.basename(a))[0].endswith(".srt") or len(atuais) > 1:
                    base = os.path.splitext(os.path.basename(a))[0]
                alvo = conversor.nome_livre(pasta_final, base, ext)
                shutil.move(a, alvo)
                criados.append(alvo)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    aviso = ""
    if pulados:
        aviso = f"{len(pulados)} arquivo(s) não combinam com nenhum passo e ficaram de fora: {', '.join(pulados[:4])}"
    if notas:
        aviso = (aviso + " · " if aviso else "") + " · ".join(notas[:3])
    if not criados and not cancelado():
        raise ErroReceita(aviso or "Nenhum arquivo mudou com essa receita.")
    return {"criados": criados, "aviso": aviso}


# ------------------------------------------------------------------ pasta vigiada
class Vigia:
    """Olha as pastas a cada poucos segundos. Arquivo novo (que parou de crescer) passa pela receita;
    o resultado vai para a subpasta "Prontos"."""
    INTERVALO = 4

    def __init__(self, avisar):
        self.avisar = avisar
        self.pastas = []          # [{pasta, passos, nome, ligada}]
        self._vistos = {}         # pasta -> {arquivo: (tamanho, mtime)}
        self._esperando = {}      # arquivo -> (tamanho, vezes)
        self._trava = threading.Lock()
        self._fio = None
        self._parar = False

    def definir(self, pastas):
        with self._trava:
            novas = [p for p in pastas or [] if p.get("pasta") and p.get("passos")]
            for p in novas:
                if p.get("ligada", True) and p["pasta"] not in self._vistos:
                    self._vistos[p["pasta"]] = self._listar(p["pasta"])     # o que já estava lá não é mexido
            self.pastas = novas
        if any(p.get("ligada", True) for p in self.pastas) and not (self._fio and self._fio.is_alive()):
            self._parar = False
            self._fio = threading.Thread(target=self._laco, daemon=True)
            self._fio.start()

    @staticmethod
    def _listar(pasta):
        r = {}
        try:
            with os.scandir(pasta) as it:
                for e in it:
                    if e.is_file() and not e.name.startswith((".", "~$")) and not e.name.endswith((".tmp", ".part", ".crdownload")):
                        st = e.stat()
                        r[e.path] = (st.st_size, st.st_mtime)
        except OSError:
            pass
        return r

    def _laco(self):
        while not self._parar:
            time.sleep(self.INTERVALO)
            with self._trava:
                pastas = [dict(p) for p in self.pastas if p.get("ligada", True)]
            if not pastas:
                return
            for p in pastas:
                agora = self._listar(p["pasta"])
                antes = self._vistos.setdefault(p["pasta"], {})
                for c, (tam, mt) in agora.items():
                    if antes.get(c) == (tam, mt):
                        continue
                    # espera o arquivo parar de crescer (cópia ou download terminando)
                    t0, vezes = self._esperando.get(c, (-1, 0))
                    if tam != t0 or tam == 0:
                        self._esperando[c] = (tam, 0)
                        continue
                    if vezes < 1:
                        self._esperando[c] = (tam, vezes + 1)
                        continue
                    self._esperando.pop(c, None)
                    antes[c] = (tam, mt)
                    self._fazer(p, c)
                for c in list(antes):
                    if c not in agora:
                        antes.pop(c, None)

    def _fazer(self, p, arquivo):
        destino = os.path.join(p["pasta"], "Prontos")
        try:
            r = rodar([arquivo], p["passos"], destino)
            if r["criados"]:
                self.avisar(ok=True, pasta=p["pasta"], arquivo=os.path.basename(arquivo),
                            criados=[os.path.basename(c) for c in r["criados"]], destino=destino)
        except Exception as e:  # noqa: BLE001
            self.avisar(ok=False, pasta=p["pasta"], arquivo=os.path.basename(arquivo), erro=str(e)[:200])
