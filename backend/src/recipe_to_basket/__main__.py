import uvicorn

from recipe_to_basket.config import settings

if __name__ == "__main__":
    uvicorn.run(
        "recipe_to_basket.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.app_env == "local",
    )
