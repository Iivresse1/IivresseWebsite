from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from service.auth.accounts import Credentials, EmailAddress, PasswordReset, Registration


router=APIRouter(prefix="/api/auth")


def get_user_id(request:Request)->str:
    """校验登录 Cookie 并返回此请求的用户 ID。"""
    auth=request.app.state.auth
    account=auth.resolve(request.cookies.get(auth.cookie_name))
    if account is None:
        raise HTTPException(401,"请先登录")
    return account["user_id"]


UserId=Annotated[str,Depends(get_user_id)]


def signed_in(request, response, result):
    """设置新登录会话 Cookie，并撤销当前浏览器原先持有的会话。"""
    auth=request.app.state.auth
    token, account = result
    auth.logout(request.cookies.get(auth.cookie_name))
    response.set_cookie(auth.cookie_name, token, max_age=auth.cookie_max_age,
                        httponly=True, secure=request.url.scheme == 'https', samesite='strict')
    return {'authenticated': True, **account}

@router.get('/session')
def session(request: Request):
    """读取当前登录状态，未登录时只返回公开状态。"""
    auth=request.app.state.auth
    resolved = auth.resolve(request.cookies.get(auth.cookie_name))
    return {'authenticated': True, **resolved} if resolved else {'authenticated': False}


@router.get('/users/search', dependencies=[Depends(get_user_id)])
def search_users(
    request: Request,
    q: str,
    offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
):
    """搜索公开账号资料，多读取一条来判断是否还有下一页。"""
    users = request.app.state.auth.search_users(q, offset, limit + 1)
    return {'users': users[:limit], 'offset': offset, 'limit': limit, 'has_more': len(users) > limit}


@router.get('/users/{user_id}', dependencies=[Depends(get_user_id)])
def get_user(request: Request, user_id: str):
    """供持有有效网站会话的调用方按 ID 查询公开账号资料。"""
    user = request.app.state.auth.get_user(user_id)
    if user is None:
        raise HTTPException(404, '用户不存在')
    return user


@router.post('/register/code')
def send_registration_code(request: Request, body: EmailAddress):
    """为尚未注册的邮箱发送注册验证码，发送失败不创建账号。"""
    auth=request.app.state.auth
    email_verify=request.app.state.email_verify
    if auth.email_registered(body.email):
        raise HTTPException(409, '邮箱已被使用')
    try:
        email_verify.send(body.email, 'register')
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return {'message': '验证码已发送，请查收邮箱', 'cooldown': 60}

@router.post('/register', status_code=201)
def register(request: Request, response: Response, body: Registration):
    """消费注册验证码后创建账号并自动登录。"""
    auth=request.app.state.auth
    email_verify=request.app.state.email_verify
    try:
        email_verify.verify(body.email, 'register', body.code)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    try:
        return signed_in(request, response, auth.register(body))
    except ValueError as error:
        raise HTTPException(409, str(error)) from error

@router.post('/reset/code')
def send_reset_code(request: Request, body: EmailAddress):
    """统一找回发码提示及冷却，只向已有注册邮箱实际发信。"""
    auth=request.app.state.auth
    email_verify=request.app.state.email_verify
    try:
        email_verify.send(body.email, 'reset', deliver=auth.email_registered(body.email))
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return {'message': '若该邮箱已注册，验证码将发送至邮箱', 'cooldown': 60}

@router.post('/reset')
def reset_password(request: Request, body: PasswordReset):
    """消费找回验证码后重置密码并撤销全部旧会话，不签发新会话。"""
    auth=request.app.state.auth
    email_verify=request.app.state.email_verify
    try:
        email_verify.verify(body.email, 'reset', body.code)
        auth.reset_password(body)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return {'message': '密码已重置，请使用新密码登录'}

@router.post('/login')
def login(request: Request, response: Response, body: Credentials):
    """核对账号密码并登录，验证失败时不修改现有会话。"""
    auth=request.app.state.auth
    try:
        return signed_in(request, response, auth.login(body))
    except ValueError as error:
        raise HTTPException(401, str(error)) from error

@router.post('/logout')
def logout(request: Request, response: Response):
    """撤销当前会话并清除浏览器 Cookie。"""
    auth=request.app.state.auth
    auth.logout(request.cookies.get(auth.cookie_name))
    response.delete_cookie(auth.cookie_name, httponly=True,
                           secure=request.url.scheme == 'https', samesite='strict')
    return {'authenticated': False}

