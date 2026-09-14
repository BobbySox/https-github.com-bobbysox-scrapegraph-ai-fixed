import asyncio
from typing import Any, AsyncIterator, Iterator, List, Optional, Union

import aiohttp
import async_timeout
from langchain_core.documents import Document

from undetected_playwright import Malenia

from ..utils import Proxy, dynamic_import, get_logger, parse_or_search_proxy

logger = get_logger("web-loader")


def _warn_on_error_status(response: Any, url: str) -> None:
    """Log a warning when a navigation returned an HTTP error status.

    Playwright's ``page.goto()`` returns the main-frame ``Response``, but the
    scrapers only keep ``page.content()``. Without this check an error page
    (404, 403, 500, a captcha wall, a login redirect) is indistinguishable
    from the intended document once it reaches the LLM, which then produces a
    confidently wrong answer with no signal that anything went wrong.

    This mirrors the behaviour of the ``use_soup=True`` path in ``FetchNode``:
    it warns rather than raising, so scraping error pages on purpose keeps
    working.

    Args:
        response: The ``Response`` returned by ``page.goto()``; may be ``None``
            (for example on a same-document navigation) or lack a usable status.
        url: The URL that was requested, used in the warning message.
    """
    status = getattr(response, "status", None)
    if isinstance(status, int) and status >= 400:
        logger.warning(
            f"Received HTTP {status} for {url}; the scraped content is likely "
            "an error page, not the intended document."
        )


class ChromiumLoader:
    """Scrapes HTML pages from URLs using a (headless) instance of the
    Chromium web driver with proxy protection.

    Attributes:
        backend: The web driver backend library; defaults to 'playwright'.
        browser_config: A dictionary containing additional browser kwargs.
        headless: Whether to run browser in headless mode.
        proxy: A dictionary containing proxy settings; None disables protection.
        urls: A list of URLs to scrape content from.
        requires_js_support: Flag to determine if JS rendering is required.
    """

    def __init__(
        self,
        urls: List[str],
        *,
        backend: str = "playwright",
        headless: bool = True,
        proxy: Optional[Proxy] = None,
        load_state: str = "domcontentloaded",
        requires_js_support: bool = False,
        storage_state: Optional[str] = None,
        browser_name: str = "chromium",  # default chromium
        retry_limit: int = 1,
        timeout: int = 60,
        **kwargs: Any,
    ):
        """Initialize the loader with a list of URL paths.

        Args:
            backend: The web driver backend library; defaults to 'playwright'.
            headless: Whether to run browser in headless mode.
            proxy: A dictionary containing proxy information; None disables protection.
            urls: A list of URLs to scrape content from.
            requires_js_support: Whether to use JS rendering for scraping.
            retry_limit: Maximum number of retry attempts for scraping. Defaults to 3.
            timeout: Maximum time in seconds to wait for scraping. Defaults to 10.
            kwargs: A dictionary containing additional browser kwargs.

        Raises:
            ImportError: If the required backend package is not installed.
        """
        # Only known backends map to an actual importable package; an
        # unrecognized backend string (e.g. a typo) is not a package name to
        # go fetch -- it's simply invalid, and is reported as such (a
        # ValueError) when it's actually used in scrape()/lazy_load(),
        # rather than as a misleading "pip install <backend>" ImportError
        # here at construction time.
        known_backends = {"playwright", "selenium"}
        if backend in known_backends:
            message = (
                f"{backend} is required for ChromiumLoader. "
                f"Please install it with `pip install {backend}`."
            )
            dynamic_import(backend, message)

        # None is allowed through here (e.g. as a not-yet-configured
        # placeholder) and instead fails naturally, like any other
        # non-iterable, once lazy_load()/alazy_load() actually iterate it.
        # Other non-iterable types (e.g. an int) are rejected immediately,
        # since that's unambiguously a caller mistake worth surfacing early.
        if urls is not None and not hasattr(urls, "__iter__"):
            raise TypeError(
                f"urls must be an iterable of URLs (e.g. a list of strings), "
                f"got {type(urls).__name__}"
            )

        self.browser_config = kwargs
        self.headless = headless
        self.proxy = parse_or_search_proxy(proxy) if proxy else None
        self.urls = urls
        self.load_state = load_state
        self.requires_js_support = requires_js_support
        self.storage_state = storage_state
        self.backend = kwargs.get("backend", backend)
        self.browser_name = kwargs.get("browser_name", browser_name)
        self.retry_limit = kwargs.get("retry_limit", retry_limit)
        self.timeout = kwargs.get("timeout", timeout)

    async def scrape(self, url: str) -> str:
        if self.requires_js_support:
            return await self.ascrape_with_js_support(url)
        if self.backend == "playwright":
            return await self.ascrape_playwright(url)
        elif self.backend == "selenium":
            try:
                return await self.ascrape_undetected_chromedriver(url)
            except Exception as e:
                raise ValueError(f"Failed to scrape with undetected chromedriver: {e}")
        else:
            raise ValueError(f"Unsupported backend: {self.backend}")

    async def ascrape_undetected_chromedriver(self, url: str) -> str:
        """
        Asynchronously scrape the content of a given URL using undetected chrome with Selenium.

        Args:
            url (str): The URL to scrape.

        Returns:
            str: The scraped HTML content or an error message if an exception occurs.
        """
        try:
            import undetected_chromedriver as uc
        except ImportError:
            raise ImportError(
                "undetected_chromedriver is required for ChromiumLoader. Please install it with `pip install undetected-chromedriver`."
            )

        logger.info(f"Starting scraping with {self.backend}...")
        results = ""
        attempt = 0

        while attempt < self.retry_limit:
            driver = None
            try:
                async with async_timeout.timeout(self.timeout):
                    # Handling browser selection
                    if self.backend == "selenium":
                        if self.browser_name == "chromium":
                            from selenium.webdriver.chrome.options import (
                                Options as ChromeOptions,
                            )

                            options = ChromeOptions()
                            options.headless = self.headless
                            # Initialize undetected chromedriver for Selenium
                            driver = uc.Chrome(options=options)
                            driver.get(url)
                            results = driver.page_source
                            logger.info(
                                f"Successfully scraped {url} with {self.browser_name}"
                            )
                            break
                        elif self.browser_name == "firefox":
                            from selenium import webdriver
                            from selenium.webdriver.firefox.options import (
                                Options as FirefoxOptions,
                            )

                            options = FirefoxOptions()
                            options.headless = self.headless
                            # Initialize undetected Firefox driver (if required)
                            driver = webdriver.Firefox(options=options)
                            driver.get(url)
                            results = driver.page_source
                            logger.info(
                                f"Successfully scraped {url} with {self.browser_name}"
                            )
                            break
                        else:
                            logger.error(
                                f"Unsupported browser {self.browser_name} for Selenium."
                            )
                            results = f"Error: Unsupported browser {self.browser_name}."
                            break
                    else:
                        logger.error(f"Unsupported backend {self.backend}.")
                        results = f"Error: Unsupported backend {self.backend}."
                        break
            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                attempt += 1
                logger.error(f"Attempt {attempt} failed: {e}")
                if attempt == self.retry_limit:
                    results = (
                        f"Error: Network error after {self.retry_limit} attempts - {e}"
                    )
            finally:
                if driver is not None:
                    driver.quit()

        return results

    async def ascrape_playwright_scroll(
        self,
        url: str,
        timeout: Union[int, None] = 30,
        scroll: int = 15000,
        sleep: float = 2,
        scroll_to_bottom: bool = False,
        browser_name: str = "chromium",  # default chrome is added
    ) -> str:
        """
        Asynchronously scrape the content of a given URL using Playwright's sync API and scrolling.

        Notes:
        - The user gets to decide between scrolling to the bottom of the page or scrolling by a finite amount of time.
        - If the user chooses to scroll to the bottom, the scraper will stop when the page height stops changing or when
        the timeout is reached. In this case, the user should opt for an appropriate timeout value i.e. larger than usual.
        - Sleep needs to be set to a value greater than 0 to allow lazy-loaded content to load.
        Additionally, if used with scroll_to_bottom=True, the sleep value should be set to a higher value, to
        make sure that the scrolling actually happens, thereby allowing the page height to change.
        - Probably the best website to test this is https://www.reddit.com/ as it has infinite scrolling.

        Args:
        - url (str): The URL to scrape.
        - timeout (Union[int, None]): The maximum time to spend scrolling. This is separate from the global timeout. If set, must be greater than 0.
        Can also be set to None, in which case the scraper will only stop when the page height stops changing.
        - scroll (float): The number of pixels to scroll down by. Defaults to 15000. Cannot be less than 5000 pixels.
        Less than this and we don't scroll enough to see any content change.
        - sleep (int): The number of seconds to sleep after each scroll, to allow the page to load.
        Defaults to 2. Must be greater than 0.

        Returns:
            str: The scraped HTML content

        Raises:
        - ValueError: If the timeout value is less than or equal to 0.
        - ValueError: If the sleep value is less than or equal to 0.
        - ValueError: If the scroll value is less than 5000.
        """
        # NB: I have tested using scrollHeight to determine when to stop scrolling
        # but it doesn't always work as expected. The page height doesn't change on some sites like
        # https://www.steelwood.amsterdam/. The site deos not scroll to the bottom.
        # In my browser I can scroll vertically but in Chromium it scrolls horizontally?!?

        if timeout is not None and timeout <= 0:
            raise ValueError(
                "If set, timeout value for scrolling scraper must be greater than 0."
            )

        if sleep <= 0:
            raise ValueError(
                "Sleep for scrolling scraper value must be greater than 0."
            )

        if scroll < 5000:
            raise ValueError(
                "Scroll value for scrolling scraper must be greater than or equal to 5000."
            )

        import time

        from playwright.async_api import async_playwright

        logger.info(f"Starting scraping with scrolling support for {url}...")

        results = ""
        attempt = 0

        while attempt < self.retry_limit:
            browser = None
            try:
                async with async_playwright() as p:
                    if browser_name == "chromium":
                        browser = await p.chromium.launch(
                            headless=self.headless,
                            proxy=self.proxy,
                            **self.browser_config,
                        )
                    elif browser_name == "firefox":
                        browser = await p.firefox.launch(
                            headless=self.headless,
                            proxy=self.proxy,
                            **self.browser_config,
                        )
                    else:
                        raise ValueError(f"Invalid browser name: {browser_name}")
                    context = await browser.new_context()
                    await Malenia.apply_stealth(context)
                    page = await context.new_page()
                    response = await page.goto(url, wait_until="domcontentloaded")
                    _warn_on_error_status(response, url)
                    await page.wait_for_load_state(self.load_state)

                    previous_height = None
                    start_time = time.time()

                    # Store the heights of the page after each scroll
                    # This is useful in case we scroll with a timer and want to stop shortly after reaching the bottom
                    # or simly when the page stops changing for some reason.
                    heights = []

                    while True:
                        current_height = await page.evaluate(
                            "document.body ? document.body.scrollHeight : document.documentElement.scrollHeight"
                        )
                        heights.append(current_height)
                        heights = heights[
                            -5:
                        ]  # Keep only the last 5 heights, to not run out of memory

                        # Break if scrolling makes no more progress, i.e. the page height
                        # stopped changing between two consecutive scrolls. This applies
                        # regardless of scroll_to_bottom: if the user asked to scroll all
                        # the way down, a stable height means we've reached the bottom; if
                        # not, a stable height means further scrolling is pointless anyway.
                        # Attention!!! This is not always reliable. Sometimes the page might not change due to lazy loading
                        # or other reasons. In such cases, the user should set a timeout.
                        if previous_height is not None and previous_height == current_height:
                            if scroll_to_bottom:
                                logger.info(f"Reached bottom of page for url {url}")
                            else:
                                logger.info(
                                    f"Page height stopped changing for url {url}; stopping scroll early."
                                )
                            break

                        previous_height = current_height

                        await page.mouse.wheel(0, scroll)
                        logger.debug(
                            f"Scrolled {url} to current height {current_height}px..."
                        )
                        time.sleep(
                            sleep
                        )  # Allow some time for any lazy-loaded content to load

                        current_time = time.time()
                        elapsed_time = current_time - start_time
                        logger.debug(f"Elapsed time: {elapsed_time} seconds")

                        if timeout:
                            if elapsed_time >= timeout:
                                logger.info(
                                    f"Reached timeout of {timeout} seconds for url {url}"
                                )
                                break
                            elif len(heights) == 5 and len(set(heights)) == 1:
                                logger.info(
                                    f"Page height has not changed for url {url} for the last 5 scrolls. Stopping."
                                )
                                break

                    results = await page.content()
                    break

            except ValueError:
                # A bad argument (e.g. an invalid browser_name) fails the
                # same way on every retry -- surface it immediately instead
                # of masking it behind a generic "failed after N attempts"
                # RuntimeError.
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError, Exception) as e:
                attempt += 1
                logger.error(f"Attempt {attempt} failed: {e}")
                if attempt == self.retry_limit:
                    results = (
                        f"Error: Network error after {self.retry_limit} attempts - {e}"
                    )
            finally:
                if browser is not None:
                    await browser.close()

        return results

    async def ascrape_playwright(self, url: str, browser_name: str = "chromium") -> str:
        """
        Asynchronously scrape the content of a given URL using Playwright's async API.

        Args:
            url (str): The URL to scrape.

        Returns:
            str: The scraped HTML content

        Raises:
            RuntimeError: When retry limit is reached without successful scraping
            ValueError: When an invalid browser name is provided
        """
        from playwright.async_api import async_playwright

        if browser_name not in ("chromium", "firefox"):
            # A bad argument fails the same way on every retry -- validate it
            # up front and raise immediately, instead of retrying it inside
            # the loop below and masking it behind a "failed after N
            # attempts" RuntimeError.
            raise ValueError(f"Invalid browser name: {browser_name}")

        logger.info(f"Starting scraping with {self.backend}...")
        results = ""
        attempt = 0

        while attempt < self.retry_limit:
            browser = None
            try:
                async with async_playwright() as p, async_timeout.timeout(self.timeout):
                    if browser_name == "chromium":
                        browser = await p.chromium.launch(
                            headless=self.headless,
                            proxy=self.proxy,
                            **self.browser_config,
                        )
                    else:
                        browser = await p.firefox.launch(
                            headless=self.headless,
                            proxy=self.proxy,
                            **self.browser_config,
                        )
                    context = await browser.new_context(
                        storage_state=self.storage_state,
                        ignore_https_errors=True,
                    )
                    await Malenia.apply_stealth(context)
                    page = await context.new_page()
                    response = await page.goto(url, wait_until="domcontentloaded")
                    _warn_on_error_status(response, url)
                    await page.wait_for_load_state(self.load_state)
                    results = await page.content()
                    logger.info("Content scraped")
                    return results
            except (aiohttp.ClientError, asyncio.TimeoutError, Exception) as e:
                attempt += 1
                logger.error(f"Attempt {attempt} failed: {e}")
                if attempt == self.retry_limit:
                    raise RuntimeError(
                        f"Failed to scrape after {self.retry_limit} attempts: {str(e)}"
                    )
            finally:
                if browser is not None:
                    await browser.close()

    async def ascrape_with_js_support(
        self, url: str, browser_name: str = "chromium"
    ) -> str:
        """
        Asynchronously scrape the content of a given URL by rendering JavaScript using Playwright.

        Args:
            url (str): The URL to scrape.

        Returns:
            str: The fully rendered HTML content after JavaScript execution

        Raises:
            RuntimeError: When retry limit is reached without successful scraping
            ValueError: When an invalid browser name is provided
        """
        from playwright.async_api import async_playwright

        if browser_name not in ("chromium", "firefox"):
            # A bad argument fails the same way on every retry -- validate it
            # up front and raise immediately, instead of retrying it inside
            # the loop below and masking it behind a "failed after N
            # attempts" RuntimeError.
            raise ValueError(f"Invalid browser name: {browser_name}")

        logger.info(f"Starting scraping with JavaScript support for {url}...")
        attempt = 0

        while attempt < self.retry_limit:
            browser = None
            try:
                async with async_playwright() as p, async_timeout.timeout(self.timeout):
                    if browser_name == "chromium":
                        browser = await p.chromium.launch(
                            headless=self.headless,
                            proxy=self.proxy,
                            **self.browser_config,
                        )
                    else:
                        browser = await p.firefox.launch(
                            headless=self.headless,
                            proxy=self.proxy,
                            **self.browser_config,
                        )
                    context = await browser.new_context(
                        storage_state=self.storage_state
                    )
                    page = await context.new_page()
                    response = await page.goto(url, wait_until="networkidle")
                    _warn_on_error_status(response, url)
                    results = await page.content()
                    logger.info("Content scraped after JavaScript rendering")
                    return results
            except (aiohttp.ClientError, asyncio.TimeoutError, Exception) as e:
                attempt += 1
                logger.error(f"Attempt {attempt} failed: {e}")
                if attempt == self.retry_limit:
                    raise RuntimeError(
                        f"Failed to scrape after {self.retry_limit} attempts: {str(e)}"
                    )
            finally:
                if browser is not None:
                    await browser.close()

    def _get_scraping_fn(self):
        """Resolve the scraping coroutine function for the configured backend.

        The backend name doesn't always match the method name 1:1 (e.g.
        "selenium" is implemented by ``ascrape_undetected_chromedriver``),
        so this centralizes the mapping instead of guessing via
        ``getattr(self, f"ascrape_{self.backend}")``.
        """
        if self.requires_js_support:
            return self.ascrape_with_js_support
        if self.backend == "selenium":
            return self.ascrape_undetected_chromedriver
        return getattr(self, f"ascrape_{self.backend}")

    def load(self) -> List[Document]:
        """Load all documents synchronously."""
        return list(self.lazy_load())

    async def aload(self) -> List[Document]:
        """Load all documents asynchronously."""
        return [doc async for doc in self.alazy_load()]

    def lazy_load(self) -> Iterator[Document]:
        """
        Lazily load text content from the provided URLs.

        This method yields Documents one at a time as they're scraped,
        instead of waiting to scrape all URLs before returning.

        Yields:
            Document: The scraped content encapsulated within a Document object.
        """
        scraping_fn = self._get_scraping_fn()

        for url in self.urls:
            html_content = asyncio.run(scraping_fn(url))
            metadata = {"source": url}
            # A scraper may legitimately return None (nothing was scraped) or,
            # for a custom/backend-specific scraper, a non-string value.
            # Document.page_content is typed as a required str, so a normal
            # constructor call would reject those; model_construct bypasses
            # that validation and stores whatever was returned as-is.
            yield Document.model_construct(page_content=html_content, metadata=metadata)

    async def alazy_load(self) -> AsyncIterator[Document]:
        """
        Asynchronously load text content from the provided URLs.

        This method leverages asyncio to initiate the scraping of all provided URLs
        simultaneously. It improves performance by utilizing concurrent asynchronous
        requests. Each Document is yielded as soon as its content is available,
        encapsulating the scraped content.

        Yields:
            Document: A Document object containing the scraped content, along with its
            source URL as metadata.
        """
        scraping_fn = self._get_scraping_fn()

        tasks = [scraping_fn(url) for url in self.urls]
        results = await asyncio.gather(*tasks)
        for url, content in zip(self.urls, results):
            metadata = {"source": url}
            # See the comment in lazy_load(): content may be None or
            # non-string, which a validated Document(...) call would reject.
            yield Document.model_construct(page_content=content, metadata=metadata)
