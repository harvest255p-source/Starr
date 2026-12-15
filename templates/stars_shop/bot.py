import os, asyncio
os.environ["TEMPLATE_KIND"] = "stars_shop"
from templates.runtime import main
if __name__ == "__main__": asyncio.run(main())
