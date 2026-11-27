import io
import re

def deduplicate_doubled_chars(text: str) -> str:
    """
    Detecta se o texto possui a anomalia de duplicação consecutiva de caracteres
    (ex: VVEENNDDEEDDOORR, BBrruunnoo, DDiiaass) e a corrige palavra por palavra.
    """
    # Lista de marcadores comuns de duplicação em DANFEs
    marcadores = ("VVEENNDDEEDDOORR", "EEMMIISSSSÃÃOO", "CCLIIEENNTTEE", "CCHHAASSSSII", "NNOOMMEE")
    if not any(m in text for m in marcadores):
        return text

    def fix_word(w: str) -> str:
        if len(w) < 2 or len(w) % 2 != 0:
            return w
        # Verifica se todos os pares adjacentes de letras são idênticos
        for i in range(0, len(w), 2):
            if w[i] != w[i+1]:
                return w
        # Retorna apenas uma das letras de cada par
        return "".join(w[i] for i in range(0, len(w), 2))

    return re.sub(r'[A-Za-zÀ-ÿ0-9]+', lambda m: fix_word(m.group(0)), text)


def _casar_modelo(v_str: str, modelos: list[str]) -> str | None:
    if not v_str or not modelos:
        return None
    v = v_str.upper().strip()
    v_words = [w for w in re.split(r'[^A-Z0-9]+', v) if len(w) >= 2]

    # 1. Match inteligente por Tokens (maior tamanho do modelo cadastrado vence)
    for mod in sorted(modelos, key=len, reverse=True):
        mod_upper = mod.upper()
        mod_words = [w for w in re.split(r'[^A-Z0-9]+', mod_upper) if len(w) >= 2]
        if mod_words and all(w in v_words for w in mod_words):
            return mod

    # 2. Fallback: Match de substring exato (maior tamanho vence)
    for mod in sorted(modelos, key=len, reverse=True):
        if mod.upper() in v:
            return mod
    return None


def _match_veiculo_pasta(v_str: str, loja: str | None = None) -> str:
    try:
        from services.database import get_modelos_disponiveis
    except Exception:
        return v_str

    if loja:
        try:
            modelos_loja = get_modelos_disponiveis(loja)
            hit = _casar_modelo(v_str, modelos_loja)
            if hit:
                return hit
        except Exception:
            pass

    try:
        modelos = get_modelos_disponiveis()
        hit = _casar_modelo(v_str, modelos)
        if hit:
            return hit
    except Exception:
        pass

    return v_str


_PREPOSICOES_CURTAS = {"DE", "DA", "DO", "DI", "DU", "EL", "LA", "LE", "LI", "LU", "JO", "ZE", "ZÉ", "SR", "DR"}


def extrair_vendedor_de_texto(texto: str, loja: str | None = None, exc_nomes: set[str] | None = None) -> str | None:
    """
    Identifica e normaliza o nome do vendedor em textos de NF-e (DANFE ou XML <infCpl>):
    1. Match por CPF do vendedor na tabela usuarios (100% exato quando cadastrado).
    2. Extração com suporte a acentos + remoção de sigla de filial (ex.: 'GB Claudio Mueller Vend VN').
    3. Match canônico opcional pelo nome nos usuários ativos.
    """
    if not texto or not texto.strip():
        return None

    if exc_nomes is None:
        try:
            from services.database import get_exclusoes_loja
            _, _, exc_nomes = get_exclusoes_loja()
        except Exception:
            exc_nomes = set()

    # Camada 1: match exato pelo CPF do vendedor informado após VENDEDOR
    m_cpf = re.search(
        r'VENDEDOR\s*[:\-\*]?[^\n*]{0,120}?CPF\s*[:\-]?\s*(\d{3}[.\s]?\d{3}[.\s]?\d{3}-?\d{2})',
        texto,
        re.I,
    )
    if m_cpf:
        cpf_dig = re.sub(r'\D', '', m_cpf.group(1))
        if len(cpf_dig) == 11:
            try:
                import services.database as db_mod
                from core.db import get_db_conn
                with get_db_conn(db_mod.DB_NAME) as conn:
                    cur = conn.cursor()
                    cur.execute(
                        "SELECT nome FROM usuarios "
                        "WHERE REPLACE(REPLACE(REPLACE(cpf,'.',''),'-',''),'/','') = ? "
                        "AND ativo = 1 LIMIT 1",
                        (cpf_dig,),
                    )
                    row = cur.fetchone()
                    if row and row[0] and row[0].strip():
                        return row[0].strip()
            except Exception:
                pass

    # Camada 2: extrai o nome próximo a VENDEDOR e limpa siglas/cargos (padrão NBS/ERP)
    m_vend = re.search(
        r'VENDEDOR\s*[:\-\*]?\s*([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ0-9 \.\-/]{1,60}?)'
        r'(?=\s*(?:\bVend(?:edor)?\b|\bConsultor\b|\bCPF\b|\bCNPJ\b|\*|\||;|\n|$))',
        texto,
        re.I,
    )
    if not m_vend:
        return None

    cand = re.sub(r'\s+', ' ', m_vend.group(1)).strip(" .,-:/")
    cand = re.sub(
        r'\s*\b(?:VEND(?:\s+(?:VN|VD|VU))?|VENDEDOR|CONSULTOR|VN|VD)\b.*$',
        '',
        cand,
        flags=re.I,
    ).strip(" .,-:/")

    # Remove prefixos explícitos tipo "GB - " ou "F01 / "
    cand = re.sub(r'^[A-Z0-9]{2,4}\s*[-/]\s+', '', cand).strip()

    palavras = cand.split()
    if len(palavras) >= 3:
        p0, p1 = palavras[0], palavras[1]
        if p0.upper() not in _PREPOSICOES_CURTAS and p0.isalpha() and p0.isupper():
            if len(p0) == 2 or (len(p0) == 3 and any(ch.islower() for ch in p1)):
                cand = " ".join(palavras[1:])

    if not cand or cand.upper() == "CLIENTE" or any(n in cand.upper() for n in exc_nomes):
        return None

    # Camada 3: se houver usuário ativo com o mesmo nome, usa a grafia oficial do cadastro
    try:
        import services.database as db_mod
        from core.db import get_db_conn
        loja_up = (loja or "").strip().upper()
        with get_db_conn(db_mod.DB_NAME) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT nome FROM usuarios "
                "WHERE UPPER(TRIM(nome)) = UPPER(?) AND ativo = 1 "
                "ORDER BY CASE WHEN UPPER(TRIM(loja)) = ? THEN 0 ELSE 1 END LIMIT 1",
                (cand, loja_up),
            )
            row = cur.fetchone()
            if row and row[0] and row[0].strip():
                return row[0].strip()
    except Exception:
        pass

    return cand


def _extrair_telefone_texto(texto: str) -> str | None:
    _texto_tel = re.sub(
        r'\((\d{2})\)\s*(\d{4,5})[\-\s]?(\d{4})',
        lambda m: m.group(1) + m.group(2) + m.group(3),
        texto,
    )
    _UF = r'(?:AC|AL|AP|AM|BA|CE|DF|ES|GO|MA|MT|MS|MG|PA|PB|PR|PE|PI|RJ|RN|RS|RO|RR|SC|SP|SE|TO)'
    for _tel_pat in [
        r'(?:FONE|FAX)[^\n]*?(\d{10,11})',
        r'(?:FONE|FAX)[^\n]{0,25}\n[^\n]*?(\b\d{10,11}\b)',
        r'\b(\d{10,11})\s+' + _UF + r'\b',
        r'(?m)^\s*(\d{10,11})\s*$',
        r'(?m)^\s*(\d{10,11})\b',
    ]:
        _tm = re.search(_tel_pat, _texto_tel, re.I)
        if _tm:
            return _tm.group(1)
    return None


def extract_data_from_pdf(conteudo: bytes, loja: str | None = None) -> dict:
    """
    Extrai dados de Nota Fiscal (DANFE) ou Proposta Comercial a partir do conteúdo do PDF.
    Retorna um dicionário com os campos encontrados ou {"erro": "..."} se falhar.
    """
    try:
        import pdfplumber
    except ImportError:
        return {"erro": "pdfplumber não instalado. Execute: pip install pdfplumber"}

    try:
        with pdfplumber.open(io.BytesIO(conteudo)) as pdf:
            texto = "\n".join(p.extract_text() or "" for p in pdf.pages)
    except Exception as e:
        return {"erro": f"Não foi possível ler o PDF: {e}"}

    # Tratamento amigável para PDFs escaneados / imagens
    if not texto.strip() or len(texto.strip()) < 25:
        return {"erro": "scanned"}

    # Aplica de-duplicação inteligente
    texto = deduplicate_doubled_chars(texto)

    dados: dict = {}
    _re_cnpj = r'\d{2}[.\s]?\d{3}[.\s]?\d{3}/\d{4}-?\d{2}'
    _re_cpf  = r'\d{3}[.\s]?\d{3}[.\s]?\d{3}-?\d{2}'
    _norm    = lambda s: re.sub(r'\D', '', s)

    # Obter lista de CNPJs, domínios e nomes da própria concessionária a serem ignorados
    try:
        from services.database import get_exclusoes_loja
        _exc, _exc_doms, _exc_nomes = get_exclusoes_loja()
    except Exception:
        _exc, _exc_doms, _exc_nomes = set(), set(), set()

    e_nfe      = bool(re.search(r'DANFE|NF-e|NOTA FISCAL ELETR[ÔO]NICA', texto, re.I))
    e_proposta = bool(re.search(r'Proposta\s*[-–]\s*Novo|Proposta Ativa|Proposta de Venda', texto, re.I))

    # ═══════════════════════════════════════════════════════════════════════════
    # CAMPOS COMUNS — Chassi, Veículo, Cor
    # ═══════════════════════════════════════════════════════════════════════════
    
    # 1. Chassi
    m_chassi = re.search(r'\b([A-HJ-NPR-Z0-9]{17})\b', texto)
    if m_chassi:
        dados["chassi"] = m_chassi.group(1)

    # 2. Veículo
    _MARCAS = (r'RANGER|MAVERICK|BRONCO|TERRITORY|MUSTANG|TRANSIT|CARGO'
               r'|F-?150|F-?250|F-?350|EXPLORER|EDGE|ESCAPE|ECOSPORT|COURIER|CONNECT'
               r'|COMPASS|RENEGADE|COMMANDER|GS3|GS4|AION|HYPTEC|EMKOO|EMZOOM')
    for pat in [
        r'MODELO\s*[:\-]\s*([A-Za-zÀ-ÿ0-9][A-Za-zÀ-ÿ0-9 \-\.\/]{1,55}?)(?=\s*(?:\||\n|CHASSI|COR|ANO|RENAVAN|RENAVAM|$))',
        r'Ve[íi]culo\s*[:\-]\s*([A-Za-zÀ-ÿ0-9][A-Za-zÀ-ÿ0-9 \-\.\/]{1,60}?)(?=\s*(?:\||\n|Ano|Cor|Motor|Chassi|$))',
    ]:
        m = re.search(pat, texto, re.I)
        if m:
            raw = m.group(1).strip().rstrip(".,;=/ ")
            dados["veiculo_bruto"] = raw
            dados["veiculo"] = _match_veiculo_pasta(raw, loja=loja)
            break

    if not dados.get("veiculo"):
        try:
            from services.database import get_modelos_disponiveis
            modelos_din = list(get_modelos_disponiveis(loja) if loja else [])
            for mg in get_modelos_disponiveis():
                if mg not in modelos_din:
                    modelos_din.append(mg)
            for mod in sorted(modelos_din, key=len, reverse=True):
                mod_clean = (mod or "").strip()
                if len(mod_clean) >= 2 and re.search(r'\b' + re.escape(mod_clean) + r'\b', texto, re.I):
                    dados["veiculo_bruto"] = mod_clean
                    dados["veiculo"] = mod_clean
                    break
        except Exception:
            pass

    if not dados.get("veiculo"):
        for pat in [
            r'\b((?:' + _MARCAS + r')[A-Za-z0-9 \-\.]{0,35}?)(?=\s*[=\(\n,/\|]|\s+COM\b|\s+SEM\b|\s+CAB|\s+ANO\b|\s+\d{4}\b)',
            r'\b((?:' + _MARCAS + r')[A-Za-z0-9 \-\.]{0,40})\b',
        ]:
            m = re.search(pat, texto, re.I)
            if m:
                raw = m.group(1).strip().rstrip(".,;=/ ")
                dados["veiculo_bruto"] = raw
                dados["veiculo"] = _match_veiculo_pasta(raw, loja=loja)
                break

    # 3. Cor
    # Primeiro tentamos via padrões com âncoras/marcadores comuns
    for cor_pat in [
        r'COR(?:\s+EXTERNA?)?\s*[:\-]\s*([A-ZÀ-ÿa-z0-9][A-ZÀ-ÿa-z0-9 \-\.\/]{1,40}?)(?=\s*(?:\||\n|PORTAS|COMB|ANO|CHASSI|MOTOR|MODELO|VE[ÍI]CULO|$))',
        r'Cor\s+Ext\.?\s*[:\-]\s*([A-ZÀ-ÿa-z0-9][A-ZÀ-ÿa-z0-9 \-\.\/]{1,40}?)(?=\s*(?:\||\n|Cor\s|Int\.|COMB|ANO|CHASSI|MOTOR|MODELO|VE[ÍI]CULO|$))',
        r'Cor\s*[:\-]\s*([A-ZÀ-ÿa-z0-9][A-ZÀ-ÿa-z0-9 \-\.\/]{1,40}?)(?=\s*(?:\||\n|Motor|Comb|Linha|Interna|Ano|Chassi|Model|$))',
        r'(?:^|\s)((?:BRANCO|PRETO|PRATA|CINZA|AZUL|VERMELHO|VERDE|AMARELO|LARANJA|MARROM|BEGE|OXFORD|ARCTIC)(?:\s+[A-ZÀ-ÿa-z0-9\-]{3,15}){0,2})',
    ]:
        m = re.search(cor_pat, texto, re.I | re.MULTILINE)
        if m:
            dados["cor"] = m.group(1).strip().rstrip(".,;=/| ")
            break

    # Caso não tenha identificado a cor, aplicamos uma busca inteligente baseada em palavras-chave próximas a rótulos de cores
    if not dados.get("cor"):
        cores_conhecidas = [
            "BRANCO", "PRETO", "PRATA", "CINZA", "AZUL", "VERMELHO", 
            "VERDE", "AMARELO", "LARANJA", "MARROM", "BEGE",
            "OXFORD", "ARCTIC"
        ]
        # Procura por "cor" ou "externa" e a cor conhecida na mesma linha, capturando o restante de forma inteligente (máx 2 modificadores de 3-15 letras)
        for c in cores_conhecidas:
            pat_fallback = r'(?:COR|Cor|cor)(?:\s+EXTERNA?)?\s*[:\-]?\s*([A-ZÀ-ÿa-z0-9]*?\b' + c + r'\b(?:\s+[A-ZÀ-ÿa-z0-9\-]{3,15}){0,2})'
            m = re.search(pat_fallback, texto, re.I)
            if m:
                dados["cor"] = m.group(1).strip().rstrip(".,;=/ ")
                break
        
        # Último caso: Procura apenas a cor isolada com marcador de cor em qualquer parte da linha
        if not dados.get("cor"):
            for c in cores_conhecidas:
                pat_linha = r'(?:COR|Cor)\s*.*?\b(' + c + r'\b(?:\s+[A-ZÀ-ÿa-z0-9\-]{3,15}){0,2})'
                m = re.search(pat_linha, texto, re.I)
                if m:
                    dados["cor"] = m.group(1).strip().rstrip(".,;=/ ")
                    break

    # ═══════════════════════════════════════════════════════════════════════════
    # DANFE (Nota Fiscal)
    # ═══════════════════════════════════════════════════════════════════════════
    if e_nfe:
        # Proposta fica em branco em DANFE, salvo se explicitamente informada
        m_prop = re.search(r'PROPOSTA\s*(?:N[º°o\.]?)?\s*[:\-]\s*0*(\d{3,10})', texto, re.I)
        if m_prop:
            dados["proposta"] = m_prop.group(1).strip()

        # Destinatário
        m = re.search(
            r'DESTINAT[AÁ]RIO\s*:\s*([A-ZÁÀÂÃÉÊÍÓÔÕÚÇÜ][^\n\-]{5,70}?)\s*-\s*'
            r'([A-ZÁÀÂÃÉÊÍÓÔÕÚÇÜ][^\n-]{5,100}?)\s*-\s*([A-ZÁa-z][^\-\n]{3,50}?)\s*-\s*([A-Z]{2})\b',
            texto, re.I)
        if m:
            nome_cand = m.group(1).strip()
            if not any(n in nome_cand.upper() for n in _exc_nomes):
                dados["nome"] = nome_cand
            addr_blk        = m.group(2).strip()
            dados["cidade"] = m.group(3).strip()
            dados["estado"] = m.group(4).strip()
            cep_m = re.search(r'\b(\d{8})\b', addr_blk)
            if cep_m:
                dados["cep"]     = cep_m.group(1)
                addr_clean       = addr_blk[:cep_m.start()].strip().rstrip(",")
                partes           = [p.strip() for p in addr_clean.split(",")]
                dados["endereco"]= ", ".join(partes[:2]) if len(partes)>=2 else addr_clean
            else:
                dados["endereco"] = addr_blk

        # Filtragem Inteligente do CNPJ do Transportador
        texto_para_cnpj = texto
        m_transp = re.search(r'TRANSPORTADOR\s*/\s*VOLUMES\s*TRANSPORTADOS', texto, re.I)
        if m_transp:
            m_dados_prod = re.search(r'DADOS\s*DOS\s*PRODUTOS|DADOS\s*ADICIONAIS', texto, re.I)
            if m_dados_prod and m_dados_prod.start() > m_transp.end():
                texto_para_cnpj = texto[:m_transp.start()] + texto[m_dados_prod.start():]
            else:
                texto_para_cnpj = texto[:m_transp.start()]

        _doc_dest = None
        _doc_re = (r'\b(?:\d{2}[\. ]?\d{3}[\. ]?\d{3}[/]\d{4}-?\d{2}|\d{3}[\. ]?\d{3}[\. ]?\d{3}-?\d{2})\b')
        for _dest_pat in [
            r'(?:CNPJ\s*/\s*CPF|CPF\s*/\s*CNPJ)\s*[:\-]?\s*(' + _doc_re + r')',
            r'(?:CNPJ\s*/\s*CPF|CPF\s*/\s*CNPJ)[^\n]*\n[^\n]*?(' + _doc_re + r')',
        ]:
            for _mm in re.finditer(_dest_pat, texto_para_cnpj, re.I):
                cand = _mm.group(1).strip()
                if _norm(cand) not in _exc:
                    _doc_dest = cand
                    break
            if _doc_dest: break

        if _doc_dest:
            dados["cpfcnpj"] = _doc_dest
        else:
            for _doc_pat in [_re_cnpj, _re_cpf]:
                for doc in re.findall(r'(?<!\d)(?:' + _doc_pat + r')(?!\d)', texto_para_cnpj):
                    if _norm(doc) not in _exc:
                        dados["cpfcnpj"] = doc.strip()
                        break
                if dados.get("cpfcnpj"): break

        if not dados.get("nome"):
            m = re.search(r'NOME/RAZ[ÃA]O SOCIAL[^\n]*\n\s*([A-ZÁÀÂÃÉÊÍÓÔÕÚÇÜ][^\n]{5,70})', texto, re.I)
            if m:
                nome_cand = m.group(1).strip()
                if not any(n in nome_cand.upper() for n in _exc_nomes):
                    # Limpa CNPJ, CPF e Data do fim do nome
                    nome_cand = re.sub(r'\s+\d{2}[\. ]?\d{3}[\. ]?\d{3}[/]\d{4}-?\d{2}\b', '', nome_cand)
                    nome_cand = re.sub(r'\s+\d{3}[\. ]?\d{3}[\. ]?\d{3}-?\d{2}\b', '', nome_cand)
                    nome_cand = re.sub(r'\s+\d{2}/\d{2}/\d{4}\b', '', nome_cand)
                    nome_cand = nome_cand.strip().rstrip(".,;=/ ")
                    dados["nome"] = nome_cand

        # Telefone (prioriza bloco do Destinatário para não capturar loja/PROCON/ALERJ)
        m_dest_blk = re.search(
            r'DESTINAT[AÁ]RIO\s*(?:/\s*REMETENTE)?(.*?)(?:FATURA|C[AÁ]LCULO\s+DO\s+IMPOSTO|TRANSPORTADOR|DADOS\s+DOS\s+PRODUTOS|$)',
            texto,
            re.I | re.S,
        )
        tel_encontrado = _extrair_telefone_texto(m_dest_blk.group(1)) if m_dest_blk else None
        if not tel_encontrado:
            tel_encontrado = _extrair_telefone_texto(texto)
        if tel_encontrado:
            dados["telefone"] = tel_encontrado

        vend_cand = extrair_vendedor_de_texto(texto, loja=loja, exc_nomes=_exc_nomes)
        if vend_cand:
            dados["vendedor"] = vend_cand

        # E-mail geralmente está ausente em DANFEs em PDF
        dados["email"] = ""

    # ═══════════════════════════════════════════════════════════════════════════
    # PROPOSTA DE VENDA / ATIVA
    # ═══════════════════════════════════════════════════════════════════════════
    elif e_proposta:
        for pat in [r'Proposta Ativa[^\n]*?N[uú]mero\s*:?\s*0*(\d{4,10})', r'Proposta[^\n]*?N[ºo°]\s*0*(\d{5,10})']:
            m = re.search(pat, texto, re.I)
            if m: 
                dados["proposta"] = m.group(1).strip()
                break

        # Cliente e CPF/CNPJ
        m = re.search(r'Cliente\s*:\s*([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ0-9 &\.\-\/]{3,70}?)(?:\s+(?:RG|CPF|CNPJ|Fone|End|Cidade|$))', texto, re.I)
        if m:
            dados["nome"] = m.group(1).strip().rstrip(".,;=/ ")
            
        doc_cliente = None
        if m:
            linha_cliente = texto[m.start():m.start() + 300].split("\n")[0]
            m_doc = re.search(r'\b(' + _re_cpf + r'|' + _re_cnpj + r')\b', linha_cliente)
            if m_doc and _norm(m_doc.group(1)) not in _exc:
                doc_cliente = m_doc.group(1).strip()

        if not doc_cliente:
            # Fallback: procura no documento inteiro, preferindo CPF (se houver) ou CNPJ que não seja da concessionária
            cpfs = [c.strip() for c in re.findall(_re_cpf, texto)]
            cnpjs = [c.strip() for c in re.findall(_re_cnpj, texto)]
            
            cpfs_filtrados = [c for c in cpfs if _norm(c) not in _exc]
            cnpjs_filtrados = [c for c in cnpjs if _norm(c) not in _exc]
            
            if cpfs_filtrados:
                doc_cliente = cpfs_filtrados[0]
            elif cnpjs_filtrados:
                doc_cliente = cnpjs_filtrados[0]

        if doc_cliente:
            dados["cpfcnpj"] = doc_cliente

        # Cidade/UF/CEP
        m_cidade = re.search(r'Cidade/UF\s*:\s*([A-Za-zÀ-ÿ ]{3,40})/([A-Z]{2})\s+CEP\s*:\s*(\d{5,8})', texto, re.I)
        if m_cidade:
            dados["cidade"] = m_cidade.group(1).strip()
            dados["estado"] = m_cidade.group(2).strip()
            dados["cep"]    = re.sub(r'\D','',m_cidade.group(3))

        # Endereço completo: pega de "End.:" até "Fone Res:" ou final da linha
        m_end = re.search(r'End\.\s*:\s*(.+?)(?=\s+Fone\s+Res\b|\n|$)', texto, re.I)
        if m_end:
            end_val = m_end.group(1).strip()
            end_val = re.sub(r'\s+N[uúºo\.]+\s*(\d+)', r', \1', end_val, flags=re.I)
            
            # Adiciona o Bairro ao endereço se houver
            m_bairro = re.search(r'Bairro\s*:\s*(.+?)(?=\s+Fone\s+Com\b|\n|$)', texto, re.I)
            if m_bairro:
                bairro_val = m_bairro.group(1).strip()
                if bairro_val:
                    end_val += f" - {bairro_val}"
            dados["endereco"] = end_val

        # E-mail (Excluindo e-mails corporativos da loja)
        m_email = re.search(r'E-mail\s*:\s*([a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,})', texto, re.I)
        if not m_email:
            m_email = re.search(r'\b([a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,})\b', texto)
        if m_email:
            email_val = m_email.group(1).lower().strip()
            dom = email_val.split("@")[-1] if "@" in email_val else ""
            if dom not in _exc_doms:
                dados["email"] = email_val

        # Telefone
        for fone_pat in [r'Fone\s+Cel\s*:\s*([\d \-]{10,20})', r'Fone\s+Com\s*:\s*([\d \-]{10,20})']:
            m_fone = re.search(fone_pat, texto, re.I)
            if m_fone:
                tel = re.sub(r'[\s\-]','',m_fone.group(1))
                if len(tel) >= 10: 
                    dados["telefone"] = tel
                    break

        # Vendedor
        # Procura por "Vendedor: [Nome]" ou "Vendedor [Nome]"
        m_vend = re.search(r'Vendedor\s*:\s*([A-Za-zÀ-ÿ0-9 \-\.\/]+?)(?:\s+-\s+Vend|\s+CPF|\s+Email|\n|$)', texto, re.I)
        if m_vend:
            vendedor_cand = m_vend.group(1).strip()
            if vendedor_cand.upper() not in ("CLIENTE", ""):
                dados["vendedor"] = vendedor_cand
        
        # Fallback vendedor
        if not dados.get("vendedor"):
            m_vend = re.search(r'Vendedor\s*[:\-]?\s*([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ ]{2,40})', texto, re.I)
            if m_vend:
                vendedor_cand = m_vend.group(1).strip()
                if vendedor_cand.upper() not in ("CLIENTE", ""):
                    dados["vendedor"] = vendedor_cand

        # Emplacamento
        if re.search(r'emplacamento\s*por\s*conta\s*d[ao]\s*(?:loja|concession\w*|revenda)', texto, re.I):
            dados["emplacamento"] = 1
        elif re.search(r'emplacamento\s*por\s*conta\s*d[o]\s*cliente', texto, re.I):
            dados["emplacamento"] = 0

        # Acessórios
        _kw_aces = [
            (r'insulfil|insulfilm|filme\b', "Insulfilme"),
            (r'protetor\s+de\s+ca[çc]amba', "Protetor de Caçamba"),
            (r'santo\s+ant[ôo]nio', "Santo Antônio"),
            (r'capota', "Capota Marítima"),
            (r'ioniza[çc]ao|ioniza[çc]ão', "Ionização")
        ]
        encontrados = [lb for pat, lb in _kw_aces if re.search(pat, texto, re.I)]
        if encontrados:
            dados["acessorios"] = ", ".join(encontrados)

    # ═══════════════════════════════════════════════════════════════════════════
    # DOCUMENTO GENÉRICO fallback
    # ═══════════════════════════════════════════════════════════════════════════
    else:
        for pat in [r'\b('+_re_cnpj+r')\b', r'\b('+_re_cpf+r')\b']:
            m = re.search(pat, texto)
            if m and _norm(m.group(1)) not in _exc:
                dados["cpfcnpj"] = m.group(1)
                break

        for pat in [r'(?:cliente|comprador)\s*[:\-]\s*([A-ZÀ-Ÿa-z][A-Za-zÀ-ÿ ]{4,60}?)(?:\n|CPF|CNPJ|Tel)', r'(?:Sr\.|Sra\.?)\s+([A-ZÀ-Ÿ][A-Za-zÀ-ÿ ]{4,50})']:
            m = re.search(pat, texto, re.I)
            if m:
                nome_cand = m.group(1).strip().rstrip(".,;")
                if not any(n in nome_cand.upper() for n in _exc_nomes):
                    dados["nome"] = nome_cand
                    break

        for pat in [r'(?:proposta|pedido)\s*[nNºo°#:\-]?\s*[:\-]?\s*(\d{4,10})', r'N[rR]\.\s*0*(\d{4,10})']:
            m = re.search(pat, texto, re.I)
            if m:
                dados["proposta"] = m.group(1).lstrip("0") or m.group(1)
                break

        m = re.search(r'(?:telefone|fone|tel|celular|cel)\s*[:\-]?\s*([\(]?\d{2}[\) \-\.]?\s?\d{4,5}[\-\. ]?\d{4})', texto, re.I)
        if m:
            dados["telefone"] = re.sub(r'[\s\-\.\(\)]','',m.group(1))

        m = re.search(r'\b([a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,})\b', texto)
        if m:
            email_val = m.group(1).lower().strip()
            dom = email_val.split("@")[-1] if "@" in email_val else ""
            if dom not in _exc_doms:
                dados["email"] = email_val

    # Garantia final: nunca retornar CNPJ, domínio de e-mail ou nome da própria loja
    if dados.get("cpfcnpj") and _norm(dados["cpfcnpj"]) in _exc:
        dados.pop("cpfcnpj", None)
    if dados.get("email"):
        dom_ext = dados["email"].split("@")[-1].lower() if "@" in dados["email"] else ""
        if dom_ext in _exc_doms:
            dados.pop("email", None)
    if dados.get("nome"):
        nome_ext = dados["nome"].strip().upper()
        if any(nome_ext == n or nome_ext.startswith(n) for n in _exc_nomes):
            dados.pop("nome", None)

    return dados
