# Coletor de Logs - Documentação

## Visão Geral
Sistema de monitoramento contínuo de arquivos de log que detecta erros e envia notificações por email via SMTP (Gmail/Outlook).

---

## Classes

### 1. LogConfig
**Propósito:** Configuração de um arquivo de log a monitorar

**Atributos:**
- `name: str` - Nome/identificador do log
- `path: str` - Caminho absoluto do arquivo

**Métodos:**
- `__post_init__()` - Valida existência do arquivo

---

### 2. EmailSender
**Propósito:** Envio de emails via SMTP

**Atributos:**
- `provedor: str` - "gmail" ou "outlook"
- `email: str` - Email remetente
- `senha: str` - Senha de app
- `smtp_server: str` - Servidor SMTP
- `smtp_port: int` - Porta SMTP (587)

**Métodos:**

#### `__init__(provedor, email, senha)`
Inicializa configuração SMTP baseada no provedor

#### `send(destinatarios, assunto, corpo) -> bool`
Envia email
- **Parâmetros:**
  - `destinatarios: List[str]` - Lista de emails
  - `assunto: str` - Assunto
  - `corpo: str` - Corpo do email
- **Retorna:** `True` se sucesso, `False` se erro

---

### 3. LogFileCollector
**Propósito:** Monitora um único arquivo de log

**Atributos:**
- `config: LogConfig` - Configuração do log
- `path: Path` - Caminho do arquivo
- `position: int` - Posição atual de leitura (bytes)

**Métodos:**

#### `_get_file_end() -> int`
Retorna posição do final do arquivo (inicialização)

#### `_is_entry_start(line) -> bool`
Detecta se linha inicia nova entrada de log
- Formatos: `dd/mm/yyyy hh:mm:ss`, `yyyy-mm-ddThh:mm:ss`, asteriscos

#### `_is_block_start(line) -> bool`
Detecta início de bloco delimitado (`BEGIN REMOTE ERROR LOG`)

#### `_is_block_end(line) -> bool`
Detecta fim de bloco delimitado (`END REMOTE ERROR LOG`)

#### `_is_error(text) -> bool`
Verifica se texto contém padrões de erro
- Padrões: `[ERROR]`, `ERROR :`, `[FATAL]`, `THREAD ERROR`, `COMMUNICATION FAILURE`, etc

#### `read_new_lines() -> List[Dict[str, str]]`
**Método principal** - Lê novas linhas desde última posição
- Detecta rotação de log (arquivo diminuiu)
- Agrupa linhas multi-linha
- Filtra apenas erros
- Retorna lista de erros detectados:
```python
  {
    'source': 'APPSERVER',
    'line': 'conteúdo completo',
    'timestamp': '2026-01-07 19:00:00-0300'
  }
```

---

### 4. LogCollectorManager
**Propósito:** Gerencia múltiplos monitores e envio de emails

**Atributos:**
- `MAX_EMAIL_SIZE: int` - Limite de 10 MB
- `MAX_TIME_SEG: int` - Limite de 90 segundos
- `collectors: List[LogFileCollector]` - Lista de coletores
- `interval: int` - Intervalo de verificação (60s)
- `error_buffer: List[Dict]` - Buffer de erros acumulados
- `email_sender: EmailSender` - Gerenciador de email
- `empresa: str` - Nome da empresa
- `cnpj: str` - CNPJ
- `email_destinatarios: List[str]` - Lista de destinatários

**Métodos:**

#### `_load_config()`
Carrega configuração do `config.txt`
- Parseia formato `chave: valor`
- Ignora comentários (`//`)
- Cria `EmailSender` e `LogFileCollector` para cada log

#### `_get_buffer_size() -> int`
Retorna tamanho total do buffer em bytes

#### `_should_send_email() -> bool`
Verifica se deve enviar email
- Buffer >= 10 MB **OU**
- Tempo >= 90 segundos

#### `_build_email_body() -> str`
Constrói corpo do email em JSON estruturado:
```json
{
  "empresa": "...",
  "cnpj": "...",
  "timestamp_envio": "...",
  "total_erros": 5,
  "tamanho_bytes": 12345,
  "erros": [...]
}
```

#### `_send_email()`
Envia email com buffer acumulado e limpa buffer

#### `check_logs()`
**Método principal do ciclo** - Verifica todos os logs
- Chama `read_new_lines()` em cada coletor
- Acumula erros no buffer
- Envia email se necessário

#### `start()`
**Método principal** - Inicia monitoramento contínuo
- Loop infinito com `sleep(60s)`
- Captura Ctrl+C para finalização graciosa

#### `stop()`
Finaliza monitoramento e envia erros restantes

---

## Configuração (config.txt)
```
// Dados da empresa
empresa: Nome Empresa
cnpj: 12345678000110

// Email
provedor: gmail
email: seu@gmail.com
senha: senha_app_16_digitos
destinatarios: ti@empresa.com, suporte@empresa.com

// Logs (repetir para múltiplos)
nome: APPSERVER
caminho: /caminho/appserver.log

nome: DBACCESS
caminho: /caminho/dbaccess.log
```

---

## Fluxo de Dados
```
config.txt
    ↓
LogCollectorManager._load_config()
    ↓
Cria EmailSender + LogFileCollectors
    ↓
Loop (60s):
  ├─ LogFileCollector.read_new_lines()
  ├─ Acumula em error_buffer
  └─ Se limite atingido → EmailSender.send()
```

---

## Detecção de Erros

**Padrões reconhecidos:**
- `[ERROR]`, `[FATAL]`
- `ERROR :`, `FATAL :`
- `TOP ERROR`, `THREAD ERROR`
- `COMMUNICATION FAILURE`, `COMMUNICATION ERROR`

**Agrupamento multi-linha:**
- Detecta início de entrada por timestamp ou asteriscos
- Agrupa linhas seguintes até próxima entrada
- Blocos `BEGIN/END REMOTE ERROR LOG` tratados separadamente

---

## Rotação de Logs

Sistema detecta quando arquivo é truncado (backup):
```python
if tamanho_atual < self.position:
    self.position = 0  # Reinicia do início
```

---

## Limites de Envio

Email enviado quando **qualquer condição** atendida:
- Buffer >= 10 MB
- Tempo >= 90 segundos desde último envio

**Proteção:** Evita spam (máximo 1 email a cada 90s) e emails gigantes (máximo 10 MB), além de conservar o limite máximo diário de envio de e-mails