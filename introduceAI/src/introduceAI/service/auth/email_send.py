"""封装环境配置、邮件内容与 SMTP 发送。"""

import os
import smtplib
import ssl
from email.message import EmailMessage


class EmailSend:
    def __init__(self):
        """从后端环境读取 SMTP 配置。"""
        self.host = os.getenv('SMTP_HOST', '')
        self.port = os.getenv('SMTP_PORT', '587')
        self.username = os.getenv('SMTP_USERNAME', '')
        self.password = os.getenv('SMTP_PASSWORD', '')
        self.sender = os.getenv('SMTP_FROM', '')
        self.security = os.getenv('SMTP_SECURITY', 'starttls')

    def send(self, email, purpose, code):
        """以受保护 SMTP 连接发送十五分钟有效的用途验证码。"""
        if not self.host or not self.sender or self.security not in {'starttls', 'ssl'}:
            raise ValueError('SMTP 未配置')
        label = {'register': '注册账号', 'reset': '找回密码'}[purpose]
        message = EmailMessage()
        message['From'] = self.sender
        message['To'] = email
        message['Subject'] = f'{label}验证码'
        message.set_content(f'您正在{label}，验证码为：{code}。\n验证码15分钟内有效，请勿向他人透露。若非本人操作，请忽略此邮件。')
        context = ssl.create_default_context()
        connection = smtplib.SMTP_SSL if self.security == 'ssl' else smtplib.SMTP
        options = {'context': context} if self.security == 'ssl' else {}
        with connection(self.host, int(self.port), timeout=15, **options) as smtp:
            if self.security == 'starttls':
                smtp.starttls(context=context)
            if self.username:
                smtp.login(self.username, self.password)
            smtp.send_message(message)
