import asyncio
from playwright.async_api import async_playwright
async def main():
    async with async_playwright() as p:
        b=await p.chromium.launch(); pg=await b.new_page()
        errs=[]
        pg.on('console', lambda m: errs.append(m.type+': '+m.text[:300]) if m.type in ('error','warning') else None)
        pg.on('pageerror', lambda e: errs.append('PAGEERR: '+str(e)[:400]))
        await pg.goto('http://127.0.0.1:8789/ui-v2-mockups-design/index.html#/'); await pg.wait_for_timeout(4000)
        print('\n'.join(errs[:8])); print('root len', await pg.evaluate("document.getElementById('root') ? document.getElementById('root').innerHTML.length : -1"))
        await b.close()
asyncio.run(main())
