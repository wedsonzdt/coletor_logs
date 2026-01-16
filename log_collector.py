"""
Coletor de Logs - Sistema de Monitoramento Contínuo
====================================================

Monitora arquivos de log, detecta erros e envia notificações por email.

Funcionalidades:
- Leitura incremental de logs (não relê arquivo inteiro)
- Detecção automática de rotação de logs
- Agrupamento de entradas multi-linha
- Buffer inteligente (limite de tamanho e tempo)
- Envio via SMTP (Gmail/Outlook)
- Email estruturado em JSON

Autor: ZDT Tech
Versão: 1.0
"""

import json
import time
import re
import sys
import smtplib
import base64
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.message import EmailMessage
from pathlib import Path
from typing import List, Dict
from dataclasses import dataclass


@dataclass
class LogConfig:
    """
    Configuração de um arquivo de log a ser monitorado.
    
    Attributes:
        name (str): Nome/identificador do arquivo de log
        path (str): Caminho absoluto do arquivo
        
    Raises:
        FileNotFoundError: Se o arquivo não existir
    """
    name: str
    path: str
    
    def __post_init__(self):
        """Valida se o arquivo existe no caminho especificado."""
        if not Path(self.path).exists():
            raise FileNotFoundError(f"Arquivo não encontrado: {self.path}")


class EmailSender:
    """
    Gerenciador de envio de emails via SMTP.
    
    Suporta Gmail e Outlook com autenticação básica (senha de app).
    
    Attributes:
        provedor (str): Provedor de email ('gmail' ou 'outlook')
        email (str): Endereço de email remetente
        senha (str): Senha de app ou senha normal
        smtp_server (str): Servidor SMTP
        smtp_port (int): Porta SMTP (587)
        
    Example:
        >>> sender = EmailSender('gmail', 'user@gmail.com', 'senha_app')
        >>> sender.send(['dest@email.com'], 'Assunto', 'Corpo')
    """

    def __init__(self, provedor: str, email: str, senha: str):
        """
        Inicializa o gerenciador de email.
        
        Args:
            provedor: 'gmail' ou 'outlook'
            email: Email remetente
            senha: Senha de app (16 dígitos para Gmail)
            
        Raises:
            ValueError: Se provedor for inválido
        """
        self.provedor = provedor.lower()
        self.email = email
        self.senha = senha

        # Configura servidor SMTP baseado no provedor
        if self.provedor == 'gmail':
            self.smtp_server = "smtp.gmail.com"
            self.smtp_port = 587

        elif self.provedor == 'outlook':
            self.smtp_server = "smtp.office365.com"
            self.smtp_port = 587

        else:
            raise ValueError("Provedor inválido. Use gmail ou outlook")

        print(f"EmailSender SMTP ativo: {self.provedor.upper()} ({self.email})")

    def send(self, destinatarios, assunto, corpo) -> bool:
        """
        Envia email via SMTP.
        
        Args:
            destinatarios (List[str]): Lista de emails destinatários
            assunto (str): Assunto do email
            corpo (str): Corpo do email (texto ou JSON)
            
        Returns:
            bool: True se enviado com sucesso, False caso contrário
            
        Note:
            - Usa TLS para segurança
            - Timeout de 15 segundos
            - Erros são logados no console
        """
        # Valida destinatários
        if not destinatarios:
            return False

        try:
            # Cria mensagem
            msg = EmailMessage()
            msg["From"] = self.email
            msg["To"] = ", ".join(destinatarios)
            msg["Subject"] = assunto
            msg.set_content(corpo)

            # Conecta e envia via SMTP
            with smtplib.SMTP(self.smtp_server, self.smtp_port, timeout=15) as server:
                server.ehlo()  # Identifica cliente
                server.starttls()  # Ativa TLS
                server.ehlo()  # Re-identifica após TLS
                server.login(self.email, self.senha)  # Autentica
                server.send_message(msg)  # Envia

            return True

        except Exception as e:
            print(f"Erro SMTP ({self.provedor}): {e}")
            return False


class LogFileCollector:
    """
    Monitor de um único arquivo de log.
    
    Realiza leitura incremental (não relê arquivo inteiro) e detecta
    automaticamente rotação de logs.
    
    Attributes:
        config (LogConfig): Configuração do log
        path (Path): Caminho do arquivo
        position (int): Posição atual de leitura em bytes
        
    Note:
        - Leitura incremental: apenas novas linhas desde última verificação
        - Detecção de rotação: quando arquivo diminui de tamanho
        - Agrupamento multi-linha: preserva stack traces e queries SQL
    """
    
    def __init__(self, config: LogConfig):
        """
        Inicializa o monitor de log.
        
        Args:
            config: Configuração do arquivo de log
            
        Note:
            Posiciona no final do arquivo (não processa histórico)
        """
        self.config = config
        self.path = Path(config.path)
        self.position = self._get_file_end()

    def _get_file_end(self) -> int:
        """
        Retorna a posição do final do arquivo.
        
        Returns:
            int: Posição em bytes do final do arquivo
            
        Note:
            Usado na inicialização para não reprocessar histórico
        """
        try:
            with open(self.path, 'r', encoding='utf-8', errors='ignore') as f:
                f.seek(0, 2)  # Vai para o fim (0 offset do fim)
                return f.tell()  # Retorna posição atual
        except Exception:
            return 0
    
    def _is_entry_start(self, line: str) -> bool:
        """
        Verifica se a linha inicia uma nova entrada de log.
        
        Args:
            line: Linha a verificar
            
        Returns:
            bool: True se linha inicia nova entrada
            
        Formatos detectados:
            - dd/mm/yyyy hh:mm:ss : (DBAccess)
            - yyyy-mm-ddThh:mm:ss (ISO 8601)
            - ********** (delimitador de asteriscos)
        """
        line = line.strip()
        
        # Formato: 23/06/2025 17:11:56 :
        if re.match(r'^\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2}\s*:', line):
            return True
        
        # Formato: 2025-06-23T17:11:56
        if re.match(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}', line):
            return True
        
        # Formato: ******************** (10+ asteriscos)
        if re.match(r'^\*{10,}', line):
            return True
        
        return False
    
    def _is_block_start(self, line: str) -> bool:
        """
        Detecta início de bloco delimitado.
        
        Args:
            line: Linha a verificar
            
        Returns:
            bool: True se linha inicia bloco
        """
        return 'BEGIN REMOTE ERROR LOG' in line

    def _is_block_end(self, line: str) -> bool:
        """
        Detecta fim de bloco delimitado.
        
        Args:
            line: Linha a verificar
            
        Returns:
            bool: True se linha finaliza bloco
        """
        return 'END REMOTE ERROR LOG' in line
    
    def _is_error(self, text: str) -> bool:
        """
        Verifica se o texto contém padrões de erro.
        
        Args:
            text: Texto completo da entrada (pode ser multi-linha)
            
        Returns:
            bool: True se contém erro
            
        Padrões detectados:
            - [ERROR], ERROR :
            - [FATAL]
            - TOP ERROR, THREAD ERROR
            - COMMUNICATION FAILURE/ERROR
        """
        text_upper = text.upper()
        error_patterns = [
            '[ERROR]', 'ERROR :', '[FATAL]',
            'TOP ERROR', 'THREAD ERROR', 'COMMUNICATION FAILURE',
            'COMMUNICATION ERROR'
        ]
        return any(pattern in text_upper for pattern in error_patterns)
    
    def read_new_lines(self) -> List[Dict[str, str]]:
        """
        Lê novas linhas desde a última posição e retorna erros encontrados.
        
        Returns:
            List[Dict]: Lista de erros, cada um com:
                - source (str): Nome do arquivo de log
                - line (str): Conteúdo completo do erro
                - timestamp (str): Timestamp de detecção
                
        Comportamento:
            1. Detecta rotação de log (arquivo diminuiu)
            2. Lê apenas novas linhas desde última posição
            3. Agrupa linhas multi-linha (stack traces, queries)
            4. Filtra apenas erros
            5. Atualiza posição para próxima leitura
            
        Note:
            - Encoding UTF-8 com fallback para caracteres inválidos
            - Preserva indentação e quebras de linha
            - Posição persistida em memória entre leituras
        """
        errors = []
        
        # Detecta rotação de log (arquivo foi truncado/copiado)
        tamanho_atual = self.path.stat().st_size
        if tamanho_atual < self.position:
            print(f"[{self.config.name}] Rotação detectada - reiniciando leitura")
            self.position = 0

        try:
            with open(self.path, 'r', encoding='utf-8', errors='ignore') as f:
                # Posiciona onde parou na última leitura
                f.seek(self.position)
                
                # Estado de agrupamento
                current_entry = []  # Linhas da entrada atual
                inside_block = False  # Dentro de bloco BEGIN/END
                
                for line in f:
                    # Remove apenas quebras de linha, mantém espaços (indentação)
                    line = line.rstrip('\n\r')
                    
                    # Ignora linhas vazias
                    if not line:
                        continue
                    
                    # ═══════════════════════════════════════════════════
                    # BLOCOS DELIMITADOS (BEGIN/END REMOTE ERROR LOG)
                    # ═══════════════════════════════════════════════════
                    
                    if self._is_block_start(line):
                        # Processa entrada anterior se existir
                        if current_entry:
                            full_entry = '\n'.join(current_entry)
                            if self._is_error(full_entry):
                                entry_dict = {
                                    'source': self.config.name,
                                    'line': full_entry,
                                    'timestamp': time.strftime('%Y-%m-%d %H:%M:%S%z')
                                }
                                errors.append(entry_dict)
                        
                        # Inicia novo bloco
                        current_entry = [line]
                        inside_block = True
                        continue
                    
                    if self._is_block_end(line):
                        # Finaliza bloco
                        current_entry.append(line)
                        full_entry = '\n'.join(current_entry)
                        entry_dict = {
                            'source': self.config.name,
                            'line': full_entry,
                            'timestamp': time.strftime('%Y-%m-%d %H:%M:%S%z')
                        }
                        errors.append(entry_dict)
                        current_entry = []
                        inside_block = False
                        continue
                    
                    if inside_block:
                        # Acumula linhas do bloco
                        current_entry.append(line)
                        continue
                    
                    # ═══════════════════════════════════════════════════
                    # ENTRADAS NORMAIS (agrupadas por timestamp)
                    # ═══════════════════════════════════════════════════
                    
                    if self._is_entry_start(line) and current_entry:
                        # Nova entrada detectada - processa anterior
                        full_entry = '\n'.join(current_entry)
                        if self._is_error(full_entry):
                            entry_dict = {
                                'source': self.config.name,
                                'line': full_entry,
                                'timestamp': time.strftime('%Y-%m-%d %H:%M:%S%z')
                            }
                            errors.append(entry_dict)
                        current_entry = [line]
                    else:
                        # Continuação da entrada atual (multi-linha)
                        current_entry.append(line)
                
                # Processa última entrada do arquivo
                if current_entry:
                    full_entry = '\n'.join(current_entry)
                    if self._is_error(full_entry):
                        entry_dict = {
                            'source': self.config.name,
                            'line': full_entry,
                            'timestamp': time.strftime('%Y-%m-%d %H:%M:%S%z')
                        }
                        errors.append(entry_dict)
                
                # Atualiza posição para próxima leitura
                self.position = f.tell()
                
        except Exception as e:
            print(f"Erro ao ler {self.config.name}: {e}")
        
        return errors


class LogCollectorManager:
    """
    Gerenciador central do sistema de monitoramento.
    
    Orquestra múltiplos LogFileCollector, gerencia buffer de erros
    e controla envio de emails.
    
    Attributes:
        MAX_EMAIL_SIZE (int): Limite de tamanho do buffer (10 MB)
        MAX_TIME_SEG (int): Limite de tempo entre emails (90s)
        collectors (List): Lista de coletores de log
        interval (int): Intervalo de verificação (60s)
        error_buffer (List): Buffer de erros acumulados
        email_sender (EmailSender): Gerenciador de email
        
    Estratégia de envio:
        - Email enviado quando buffer >= 10 MB OU tempo >= 90s
        - Reduz volume de emails (máximo 1 a cada 90s)
        - Previne emails gigantes (máximo 10 MB)
    """
    
    # Limites de envio de email
    MAX_EMAIL_SIZE = 10_000_000  # 10 MB
    MAX_TIME_SEG = 90  # 90 segundos
    
    def __init__(self, config_path: str):
        """
        Inicializa o gerenciador.
        
        Args:
            config_path: Caminho do arquivo config.txt
            
        Raises:
            FileNotFoundError: Se config.txt não existir
            ValueError: Se configuração for inválida
        """
        self.config_path = config_path
        self.collectors: List[LogFileCollector] = []
        self.interval = 60  # Verifica logs a cada 60 segundos
        self.running = False
        self.error_buffer = []
        self.last_email_time = time.time()
        self.empresa = ""
        self.cnpj = ""
        self.email_destinatarios = []
        self.email_sender = None
        self._load_config()
    
    def _load_config(self):
        """
        Carrega configuração do arquivo config.txt.
        
        Formato esperado:
            empresa: Nome Empresa
            cnpj: 12345678000110
            provedor: gmail
            email: user@gmail.com
            senha: senha_app
            destinatarios: email1@empresa.com, email2@empresa.com
            nome: APPSERVER
            caminho: /caminho/appserver.log
            
        Note:
            - Linhas com // são comentários (ignoradas)
            - Formato: chave: valor
            - Múltiplos logs: repetir pares nome/caminho
            - Destinatários: separar por vírgula
        """
        config_data = {}
        logs = []
        current_log = {}

        # Lê arquivo linha por linha
        with open(self.config_path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()

                # Ignora linhas vazias ou comentários
                if not line or line.startswith('//'):
                    continue

                # Valida formato "chave: valor"
                if ':' not in line:
                    continue

                # Parseia chave e valor
                key, value = line.split(':', 1)
                key = key.strip().lower()
                value = value.strip()

                # Processa chaves especiais para logs
                if key == 'nome':
                    # Se já existe log sendo construído, salva
                    if current_log:
                        logs.append(current_log)
                    current_log = {'nome': value}

                elif key == 'caminho' and current_log:
                    # Adiciona caminho ao log atual
                    current_log['caminho'] = value

                elif key == 'destinatarios':
                    # Separa múltiplos emails por vírgula
                    config_data['email_destinatarios'] = [
                        e.strip() for e in value.split(',')
                    ]

                else:
                    # Outras configurações (empresa, cnpj, provedor, etc)
                    config_data[key] = value

        # Adiciona último log se existir
        if current_log:
            logs.append(current_log)

        # Extrai configurações gerais
        self.empresa = config_data.get('empresa', '')
        self.cnpj = config_data.get('cnpj', '')
        self.email_destinatarios = config_data.get('email_destinatarios', [])

        # Cria gerenciador de email
        provedor = config_data.get('provedor', 'gmail')
        email = config_data.get('email', '')
        senha = config_data.get('senha', '')

        self.email_sender = EmailSender(
            provedor=provedor,
            email=email,
            senha=senha
        )

        # Cria um coletor para cada log configurado
        for log_cfg in logs:
            config = LogConfig(
                name=log_cfg['nome'],
                path=log_cfg['caminho']
            )
            self.collectors.append(LogFileCollector(config))

        print(f"Carregados {len(self.collectors)} coletores de log")

    def _get_buffer_size(self) -> int:
        """
        Calcula tamanho total do buffer em bytes.
        
        Returns:
            int: Tamanho em bytes de todos os erros no buffer
        """
        return sum(len(e['line']) for e in self.error_buffer)
    
    def _should_send_email(self) -> bool:
        """
        Verifica se deve enviar email baseado em limites.
        
        Returns:
            bool: True se deve enviar
            
        Condições para envio:
            - Buffer >= 10 MB OU
            - Tempo >= 90 segundos desde último envio
            
        Note:
            Buffer vazio sempre retorna False
        """
        # Buffer vazio - não envia
        if not self.error_buffer:
            return False
        
        # Limite de tamanho atingido
        if self._get_buffer_size() >= self.MAX_EMAIL_SIZE:
            return True
        
        # Limite de tempo atingido
        if time.time() - self.last_email_time >= self.MAX_TIME_SEG:
            return True
        
        return False
    
    def _build_email_body(self) -> str:
        """
        Constrói corpo do email em formato JSON estruturado.
        
        Returns:
            str: JSON formatado com erros
            
        Estrutura JSON:
            {
              "empresa": "...",
              "cnpj": "...",
              "timestamp_envio": "2026-01-07 19:00:00-0300",
              "total_erros": 5,
              "tamanho_bytes": 12345,
              "erros": [
                {
                  "timestamp": "2026-01-07 19:00:00-0300",
                  "arquivo": "APPSERVER",
                  "conteudo": "23/06/2025 17:11:56 : Error : ..."
                }
              ]
            }
        """
        email_data = {
            "empresa": self.empresa,
            "cnpj": self.cnpj,
            "timestamp_envio": time.strftime('%Y-%m-%d %H:%M:%S%z'),
            "total_erros": len(self.error_buffer),
            "tamanho_bytes": self._get_buffer_size(),
            "erros": [
                {
                    "timestamp": error['timestamp'],
                    "arquivo": error['source'],
                    "conteudo": error['line']
                }
                for error in self.error_buffer
            ]
        }
        
        # Retorna JSON formatado (indentado para legibilidade)
        return json.dumps(email_data, ensure_ascii=False, indent=2)
    
    def _send_email(self):
        """
        Envia email com erros acumulados e limpa buffer.
        
        Note:
            - Buffer SEMPRE limpo após tentativa (mesmo se envio falhar)
            - Timestamp atualizado para controle de tempo
            - Loga sucesso/falha no console
        """
        # Buffer vazio - não faz nada
        if not self.error_buffer:
            return
        
        # Monta email
        assunto = f"COLETOR DE ERROS - {self.empresa} - {time.strftime('%Y-%m-%d %H:%M:%S%z')}"
        corpo = self._build_email_body()
        
        # Envia
        sucesso = self.email_sender.send(
            destinatarios=self.email_destinatarios,
            assunto=assunto,
            corpo=corpo
        )
        
        # Loga resultado
        if sucesso:
            print(f"Email enviado com {len(self.error_buffer)} erro(s) - {self._get_buffer_size() / 1024:.2f} KB")
        
        # Limpa buffer e atualiza timestamp
        # IMPORTANTE: Limpa mesmo se envio falhou (evita loop infinito)
        self.error_buffer = []
        self.last_email_time = time.time()

    def check_logs(self):
        """
        Verifica todos os logs e envia email se necessário.
        
        Fluxo:
            1. Chama read_new_lines() em cada coletor
            2. Acumula erros no buffer
            3. Verifica limites
            4. Envia email se limite atingido
            
        Note:
            Chamado a cada 60 segundos pelo loop principal
        """
        # Coleta erros de todos os coletores
        for collector in self.collectors:
            errors = collector.read_new_lines()
            self.error_buffer.extend(errors)
        
        # Verifica se deve enviar email
        if self._should_send_email():
            self._send_email()
    
    def start(self):
        """
        Inicia monitoramento contínuo.
        
        Loop principal:
            1. check_logs() - verifica logs
            2. sleep(60) - aguarda próximo ciclo
            3. Repete até Ctrl+C
            
        Note:
            - Ctrl+C chama stop() para finalização graciosa
            - Envia erros restantes antes de sair
        """
        self.running = True
        print(f"Iniciando monitoramento (intervalo: {self.interval}s)")
        print(f"Limites de envio: {self.MAX_TIME_SEG}s ou {self.MAX_EMAIL_SIZE / 1_000_000:.1f}MB")
        print("Pressione Ctrl+C para parar\n")
        
        try:
            # Loop infinito
            while self.running:
                self.check_logs()  # Verifica logs
                time.sleep(self.interval)  # Aguarda próximo ciclo
                
        except KeyboardInterrupt:
            # Ctrl+C pressionado
            print("\n\nMonitoramento interrompido pelo usuário")
            self.stop()
    
    def stop(self):
        """
        Finaliza monitoramento graciosamente.
        
        Ações:
            1. Para loop principal
            2. Envia erros restantes do buffer
            3. Loga finalização
            
        Note:
            Garante que nenhum erro seja perdido ao sair
        """
        self.running = False
        
        # Envia erros restantes se houver
        if self.error_buffer:
            print("Enviando erros restantes do buffer...")
            self._send_email()
            
        print("Coletor finalizado")


def main():
    """
    Função principal de entrada do programa.
    
    Fluxo:
        1. Carrega config.txt
        2. Inicia monitoramento
        3. Trata erros de inicialização
        
    Erros tratados:
        - FileNotFoundError: config.txt ou logs não encontrados
        - json.JSONDecodeError: erro ao parsear JSON
        - Exception: erros gerais
    """
    try:
        # Cria gerenciador e inicia monitoramento
        manager = LogCollectorManager('config.txt')
        manager.start()
        
    except FileNotFoundError as e:
        print(f"Erro: {e}")
        
    except json.JSONDecodeError as e:
        print(f"Erro ao ler arquivo de configuração: {e}")
        
    except Exception as e:
        print(f"Erro inesperado: {e}")


# Ponto de entrada do programa
if __name__ == '__main__':
    main()