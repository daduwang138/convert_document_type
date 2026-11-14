from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from .container import Container


def _get_container(request: Request) -> Container:
    return request.app.state.container


ContainerDep = Annotated[Container, Depends(_get_container)]
