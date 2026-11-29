from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import model_validator

from service.auth.routes import UserId
from service.todo.todos import Title, TodoCreate, TodoFields


router=APIRouter(prefix="/api/todos")


class TodoUpdate(TodoFields):
    """定义待办局部更新的输入。"""

    title:Title|None=None
    done:bool|None=None

    @model_validator(mode="after")
    def validate_update(self):
        """要求至少一个字段，并禁止清空标题或完成状态。"""
        if not self.model_fields_set:
            raise ValueError("请提供要修改的字段")
        if any(getattr(self,key) is None for key in self.model_fields_set & {"title","done"}):
            raise ValueError("标题和完成状态不能设为 null")
        return self


@router.get("/today")
def today(request:Request,user_id:UserId)->dict:
    """读取当前用户的今日待办视图。"""
    return request.app.state.todos.today(user_id)


@router.post("",status_code=201)
def create(body:TodoCreate,request:Request,user_id:UserId)->dict:
    """为当前用户新增一条待办。"""
    try:
        return request.app.state.todos.create(user_id,body.model_dump())
    except (ValueError,OverflowError) as error:
        raise HTTPException(422,str(error)) from error


@router.patch("/{todo_id}")
def update(todo_id:UUID,body:TodoUpdate,request:Request,user_id:UserId)->dict:
    """局部更新当前用户的一条待办。"""
    try:
        return request.app.state.todos.update(user_id,todo_id.hex,body.model_dump(exclude_unset=True))
    except KeyError as error:
        raise HTTPException(404,"待办不存在") from error
    except (ValueError,OverflowError) as error:
        raise HTTPException(422,str(error)) from error


@router.delete("/{todo_id}",status_code=204)
def delete(todo_id:UUID,request:Request,user_id:UserId)->Response:
    """删除当前用户的一条待办。"""
    try:
        request.app.state.todos.delete(user_id,todo_id.hex)
    except KeyError as error:
        raise HTTPException(404,"待办不存在") from error
    return Response(status_code=204)
