import os, asyncio
os.environ["TEMPLATE_KIND"] = "contest"
from templates.runtime import main
if __name__ == "__main__": asyncio.run(main())
