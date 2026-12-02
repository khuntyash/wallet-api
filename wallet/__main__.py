"""Start the server: python -m wallet"""

import uvicorn

from wallet.api import create_app

if __name__ == "__main__":
    uvicorn.run(create_app(), host="127.0.0.1", port=8000)
