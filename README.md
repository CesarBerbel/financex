# Sistema Web Django

Ambiente inicial para desenvolvimento de um sistema web em Django.

## Como usar

Ativar a virtualenv:

```powershell
.\.venv\Scripts\Activate.ps1
```

Instalar dependencias:

```powershell
python -m pip install -r requirements.txt
```

Aplicar migracoes:

```powershell
python manage.py migrate
```

Iniciar o servidor local:

```powershell
python manage.py runserver
```

Depois acesse `http://127.0.0.1:8000/`.

## Contas de acesso

O sistema usa um usuario customizado em `accounts.User`.

- O campo usado como username e o `email`.
- O `email` pode se repetir.
- O `NIF` e unico no sistema.
- Somente contas do tipo `Empresa` autenticam no sistema.
- Contas do tipo `Pessoa fisica` servem para funcionarios e socios vinculados a empresas.

Criar a primeira empresa administradora:

```powershell
python manage.py createsuperuser
```

O comando vai pedir `email`, `NIF`, `nome da empresa` e senha.
