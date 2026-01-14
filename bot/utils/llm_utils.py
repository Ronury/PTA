import os
import logging
from typing import Any, Dict, List, Optional
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, AIMessage, SystemMessage
from langchain_core.outputs import ChatResult, ChatGeneration
from langchain.prompts import PromptTemplate
from dotenv import load_dotenv
import asyncio
import aiohttp
import requests


import time
import random
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
# Загружаем переменные окружения
load_dotenv()

# Проверяем наличие API ключа Mistral
MISTRAL_API_KEY = os.getenv("MISTRAL_API_KEY")
if not MISTRAL_API_KEY:
    logging.warning("MISTRAL_API_KEY не установлен. LLM функциональность будет недоступна.")


# event loop для вызовов из фонового потока
_MAIN_LOOP: Optional[asyncio.AbstractEventLoop] = None

def register_main_event_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _MAIN_LOOP
    _MAIN_LOOP = loop

def get_main_event_loop() -> Optional[asyncio.AbstractEventLoop]:
    return _MAIN_LOOP


class MistralChatModel(BaseChatModel):
    """Кастомная интеграция Mistral API с поддержкой логирования токенов, метаданных и retry-логики"""

    api_key: str
    model: str = "mistral-medium-2505"
    temperature: float = 0.7
    max_tokens: int = 2000
    max_retries: int = 5  # Максимальное количество попыток

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        **kwargs: Any,
    ) -> ChatResult:
        # Преобразуем сообщения в формат Mistral
        mistral_messages = []
        for msg in messages:
            if isinstance(msg, HumanMessage):
                role = "user"
            elif isinstance(msg, AIMessage):
                role = "assistant"
            elif isinstance(msg, SystemMessage):
                role = "system"
            else:
                raise ValueError(f"Unsupported message type: {type(msg)}")
            mistral_messages.append({"role": role, "content": msg.content})

        # Формируем тело запроса
        payload = {
            "model": self.model,
            "messages": mistral_messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }

        # Опциональные параметры Mistral API
        if "top_p" in kwargs:
            payload["top_p"] = kwargs["top_p"]
        if "random_seed" in kwargs:
            payload["random_seed"] = kwargs["random_seed"]

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        #лог старта
        event = kwargs.get("usage_event", "raw_invoke")
        team_id = kwargs.get("team_id")
        employee_tg_id = kwargs.get("employee_tg_id")
        logging.info(
            f"Запуск LLM генерации: event={event}, model={self.model}, team_id={team_id}, employee_tg_id={employee_tg_id}"
        )

        # Создаем сессию с retry-логикой для 429 ошибок
        session = requests.Session()
        retry_strategy = Retry(
            total=self.max_retries,
            backoff_factor=1, # Задержка: 1s, 2s, 4s, 8s...
            status_forcelist=[429, 500, 502, 503, 504], # Повторяем при этих ошибках
            allowed_methods=["POST"] # Повторяем только POST
        )
        adapter = HTTPAdapter(max_retries=retry_strategy)
        session.mount("https://", adapter)

        last_exception = None
        start_ts = time.perf_counter()
        attempts_done = 0
        for attempt in range(self.max_retries + 1):
            try:
                response = session.post(
                    "https://api.mistral.ai/v1/chat/completions",
                    headers=headers,
                    json=payload,
                    timeout=30 # Добавляем таймаут
                )
                response.raise_for_status()
                data = response.json()
                attempts_done = attempt + 1
                break # Успех, выходим из цикла
            except requests.exceptions.HTTPError as e:
                if e.response.status_code == 429:
                    # Если это 429, логируем и позволяем retry-стратегии подождать
                    logging.warning(f"Mistral API 429 error on attempt {attempt + 1}: {e}")
                    last_exception = e
                    if attempt < self.max_retries:
                        # Рассчитываем задержку вручную, если нужно больше контроля
                        wait_time = (2 ** attempt) + random.uniform(0, 1)
                        logging.info(f"Waiting {wait_time:.2f} seconds before retry...")
                        time.sleep(wait_time)
                    continue
                else:
                    # Для других HTTP ошибок сразу поднимаем исключение
                    raise
            except Exception as e:
                logging.error(f"Unexpected error on attempt {attempt + 1}: {e}")
                last_exception = e
                if attempt < self.max_retries:
                    wait_time = (2 ** attempt) + random.uniform(0, 1)
                    time.sleep(wait_time)
                continue
        else:
            # Если все попытки исчерпаны — фиксируем длительность и логируем
            duration_ms = int((time.perf_counter() - start_ts) * 1000)
            logging.error(
                f"LLM генерация не удалась: event={event}, duration_ms={duration_ms}, attempts={self.max_retries + 1}"
            )
            raise last_exception

        # --- Обработка успешного ответа (без изменений) ---
        content = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})

        input_tokens = usage.get("prompt_tokens")
        output_tokens = usage.get("completion_tokens")
        total_tokens = usage.get("total_tokens")

        # Единый лог по завершении (usage + duration + attempts)
        duration_ms = int((time.perf_counter() - start_ts) * 1000)
        logging.info(
            (
                f"LLM: event={event}, tokens={total_tokens}, input={input_tokens}, output={output_tokens}, "
                f"duration_ms={duration_ms}, attempts={attempts_done}, team_id={team_id}, employee_tg_id={employee_tg_id}"
            )
        )

        if total_tokens is not None:
            try:
                from bot.core.database import db_add_llm_token_usage
                attempts = attempts_done if attempts_done else 1
                loop = get_main_event_loop()
                if loop and loop.is_running():
                    asyncio.run_coroutine_threadsafe(
                        db_add_llm_token_usage(
                            event=event,
                            team_id=team_id,
                            employee_tg_id=employee_tg_id,
                            provider="mistral",
                            model=self.model,
                            model_version=None,
                            input_tokens=int(input_tokens) if input_tokens else 0,
                            output_tokens=int(output_tokens) if output_tokens else 0,
                            total_tokens=int(total_tokens),
                            duration_ms=duration_ms,
                            attempts=attempts,
                        ),
                        loop,
                    )
                else:
                    logging.warning("Главный event loop не зарегистрирован — пропущена запись метрик LLM в БД")
            except Exception as e:
                logging.error(f"Ошибка записи токенов в БД: {e}")

        message = AIMessage(content=content)
        generation = ChatGeneration(message=message)
        return ChatResult(generations=[generation])

    @property
    def _llm_type(self) -> str:
        return "mistral-api"


class LLMProcessor:
    """Класс для обработки LLM запросов через Mistral API"""

    def __init__(self):
        self.llm = None
        self._sem = asyncio.Semaphore(1)
        self._session: aiohttp.ClientSession | None = None
        self._timeout = aiohttp.ClientTimeout(total=30)
        self._max_retries = 5
        self._initialize_llm()

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=self._timeout, trust_env=True)
        return self._session

    async def _call_llm_api(self, prompt: str, *, usage_event: str, team_id: int | None, employee_tg_id: int | None) -> str:
        session = await self._ensure_session()
        url = "https://api.mistral.ai/v1/chat/completions"
        model = getattr(self.llm, 'model', 'mistral-medium-2505')
        temperature = getattr(self.llm, 'temperature', 0.7)
        max_tokens = getattr(self.llm, 'max_tokens', 2000)
        headers = {
            "Authorization": f"Bearer {os.getenv('MISTRAL_API_KEY', '')}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "messages": [
                {"role": "user", "content": prompt}
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        logging.info(f"Запуск LLM генерации: event={usage_event}, model={model}, team_id={team_id}, employee_tg_id={employee_tg_id}")

        attempts = 0
        start_ts = time.perf_counter()
        data = None
        async with self._sem:
            while attempts <= self._max_retries:
                attempts += 1
                try:
                    async with session.post(url, json=payload, headers=headers) as resp:
                        if resp.status == 429 and attempts <= self._max_retries:
                            wait_time = (2 ** (attempts - 1)) + random.uniform(0, 1)
                            logging.warning(f"Mistral API 429 error on attempt {attempts}: retry in {wait_time:.2f}s")
                            await asyncio.sleep(wait_time)
                            continue
                        resp.raise_for_status()
                        data = await resp.json()
                        break
                except aiohttp.ClientResponseError as e:
                    if e.status == 429 and attempts <= self._max_retries:
                        wait_time = (2 ** (attempts - 1)) + random.uniform(0, 1)
                        logging.warning(f"Mistral 429 on attempt {attempts}: retry in {wait_time:.2f}s")
                        await asyncio.sleep(wait_time)
                        continue
                    raise
                except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                    if attempts <= self._max_retries:
                        wait_time = (2 ** (attempts - 1)) + random.uniform(0, 1)
                        logging.warning(f"LLM network error on attempt {attempts}: {e}. retry in {wait_time:.2f}s")
                        await asyncio.sleep(wait_time)
                        continue
                    raise

        if data is None:
            raise RuntimeError("Empty LLM response after retries")

        # Метрики
        duration_ms = int((time.perf_counter() - start_ts) * 1000)
        usage = data.get("usage", {}) or {}
        input_tokens = int(usage.get("prompt_tokens") or 0)
        output_tokens = int(usage.get("completion_tokens") or 0)
        total_tokens = int(usage.get("total_tokens") or (input_tokens + output_tokens))

        logging.info(
            (
                f"LLM: event={usage_event}, tokens={total_tokens}, input={input_tokens}, output={output_tokens}, "
                f"duration_ms={duration_ms}, attempts={attempts}, team_id={team_id}, employee_tg_id={employee_tg_id}"
            )
        )

        try:
            from bot.core.database import db_add_llm_token_usage
            await db_add_llm_token_usage(
                event=usage_event,
                team_id=team_id,
                employee_tg_id=employee_tg_id,
                provider="mistral",
                model=model,
                model_version=None,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                total_tokens=total_tokens,
                duration_ms=duration_ms,
                attempts=attempts,
            )
        except Exception as e:
            logging.error(f"Ошибка записи метрик LLM: {e}")

        try:
            return data["choices"][0]["message"]["content"]
        except Exception:
            return ""

    def _initialize_llm(self):
        """Инициализация LLM модели Mistral"""
        try:
            api_key = os.getenv('MISTRAL_API_KEY')
            if not api_key:
                logging.warning("Переменная окружения MISTRAL_API_KEY не настроена. LLM функциональность недоступна.")
                return

            self.llm = MistralChatModel(
                api_key=api_key,
                model="mistral-medium-2505",  # можно заменить 
                temperature=0.7,
                max_tokens=2000,
            )
            logging.info("LLM модель (Mistral) успешно инициализирована")

        except Exception as e:
            logging.error(f"Ошибка при инициализации Mistral LLM: {e}")
            self.llm = None

    def is_available(self) -> bool:
        """Проверка доступности LLM функциональности"""
        return self.llm is not None and bool(os.getenv('MISTRAL_API_KEY'))

    def daily_summarizator(self, report: str, team_id: int | None = None, questions: List[Dict] = None) -> str:
        """Функция делает саммари для PO, на основе daily отчета разработчиков"""
        if not self.is_available():
            return "❌ LLM функциональность недоступна. Проверьте настройки API ключей."

        try:
            # Формируем контекст вопросов, если они предоставлены
            context = ""
            if questions:
                context = "Контекст вопросов:\n"
                for q in questions:
                    field = q.get('field', f"Question {q.get('id', '')}")
                    text = q.get('text', 'Неизвестный вопрос')
                    context += f"- Поле: {field}, Вопрос: {text}\n"
                context += "\n"

            prompt_template = PromptTemplate(
                input_variables=["context", "report"],
                template='''
### Role
Ты - Project Manager в крупной IT компании. Твой опыт работы на данной позиции более 10 лет, ты обладаешь наиболее авторитетной экспертизой в оценке отчетов разработчиков.

### Task
Твоя задача - проанализировать отчёт, который содержит ответы разработчиков на заданные вопросы, и сделать краткое саммари. Ответы не обязательно связаны с задачами, а отражают состояние, прогресс или трудности. Учитывай контекст вопросов для правильной интерпретации ответов.

### Input 
{context}
Отчет о работе: {report}

### Output 
Проанализируй отчёт и создай саммари в следующем формате:
Не используй Markdown, при написании саммари
Саммари должны быть написаны на русском языке
Подробное саммари с ключевыми моментами, трудностями и прогрессом.
Если отчет пустой или не содержит информации, сообщи "Нет отчетов за указанный период."
Если отчет содержит негативные моменты, предложи рекомендации по их решению.
Если отчет положительный, подчеркни успехи и прогресс.
Если отчет нейтральный, отметь это и предложи пути для улучшения.
Если отчет содержит противоречивые или неполные данные, укажи на это и предложи уточняющие вопросы.
Используй простой и понятный язык, избегай технического жаргона.
Если отчет содержит много информации, постарайся сделать саммари емким и информативным, не теряя важные детали.
Если отчет содержит мало информации, постарайся извлечь максимум пользы из доступных данных
Если отчет содержит личные данные, избегай их упоминания в саммари
Если отчет содержит вопросы, постарайся ответить на них в саммари
Если отчет содержит просьбы о помощи, отметь это и предложи пути решения
Если отчет содержит предложения, отметь это и предложи пути их реализации
Учитывай колличестов вопросов в {context} при создании саммари и ответы на них {report}.
И самое главное - будь объективен и беспристрастен в своем анализе.
В саммари для каждого сотруднка выдели не более 5-7 строк, с важными моментами в его работе и на что обратить внимание
'''
            )

            prompt = prompt_template.format(context=context, report=report)
            response = self.llm.invoke(prompt, usage_event="daily_summary", team_id=team_id)
            return response.content

        except Exception as e:
            logging.error(f"Ошибка при создании саммари: {e}")
            return f"❌ Ошибка при создании саммари: {str(e)}"

    async def daily_summarizator_async(self, report: str, team_id: int | None = None, questions: List[Dict] = None) -> str:
        if not self.is_available():
            return "❌ LLM функциональность недоступна. Проверьте настройки API ключей."
        try:
            context = ""
            if questions:
                context = "Контекст вопросов:\n"
                for q in questions:
                    field = q.get('field', f"Question {q.get('id', '')}")
                    text = q.get('text', 'Неизвестный вопрос')
                    context += f"- Поле: {field}, Вопрос: {text}\n"
                context += "\n"
            prompt_template = PromptTemplate(
                input_variables=["context", "report"],
                template='''
### Role
Ты - Project Manager в крупной IT компании. Твой опыт работы на данной позиции более 10 лет, ты обладаешь наиболее авторитетной экспертизой в оценке отчетов разработчиков.

### Task
Твоя задача - проанализировать отчёт, который содержит ответы разработчиков на заданные вопросы, и сделать краткое саммари. Ответы не обязательно связаны с задачами, а отражают состояние, прогресс или трудности. Учитывай контекст вопросов для правильной интерпретации ответов.

### Input 
{context}
Отчет о работе: {report}

### Output 
Проанализируй отчёт и создай саммари в следующем формате:
Не используй Markdown, при написании саммари
Саммари должны быть написаны на русском языке
Подробное саммари с ключевыми моментами, трудностями и прогрессом.
Если отчет пустой или не содержит информации, сообщи "Нет отчетов за указанный период."
Если отчет содержит негативные моменты, предложи рекомендации по их решению.
Если отчет положительный, подчеркни успехи и прогресс.
Если отчет нейтральный, отметь это и предложи пути для улучшения.
Если отчет содержит противоречивые или неполные данные, укажи на это и предложи уточняющие вопросы.
Используй простой и понятный язык, избегай технического жаргона.
Если отчет содержит много информации, постарайся сделать саммари емким и информативным, не теряя важные детали.
Если отчет содержит мало информации, постарайся извлечь максимум пользы из доступных данных
Если отчет содержит личные данные, избегай их упоминания в саммари
Если отчет содержит вопросы, постарайся ответить на них в саммари
Если отчет содержит просьбы о помощи, отметь это и предложи пути решения
Если отчет содержит предложения, отметь это и предложи пути их реализации
Учитывай колличестов вопросов в {context} при создании саммари и ответы на них {report}.
И самое главное - будь объективен и беспристрастен в своем анализе.
В саммари для каждого сотруднка выдели не более 5-7 строк, с важными моментами в его работе и на что обратить внимание
'''
            )
            prompt = prompt_template.format(context=context, report=report)
            return await self._call_llm_api(prompt, usage_event="daily_summary", team_id=team_id, employee_tg_id=None)
        except Exception as e:
            logging.error(f"Ошибка при создании саммари (async): {e}")
            return f"❌ Ошибка при создании саммари: {str(e)}"

    def task_assessment(self, task: str, result: str, team_id: int | None = None) -> str:
        """Функция анализирует, насколько отчет разработчика соответствует поставленной задаче"""
        if not self.is_available():
            return "❌ LLM функциональность недоступна. Проверьте настройки API ключей."

        try:
            prompt_template = PromptTemplate(
                input_variables=["task", "result"],
                template="""
### Role
Ты - TeamLead в крупной IT компании. Твой опыт работы на данной позиции более 10 лет, ты обладаешь наиболее авторитетной экспертизой в оценке задач, выполняемых разработчиками.

### Task
Твоя задача - оценивать, насколько отчет разработчика о проделанной работе над определенной задачей соответствует тому, что на самом деле нужно было сделать. Оценить следует по шкале от 1 до 5.

### Input
Тебе на вход будут подаваться две сущности:
1. **task** - задача, которую разработчик должен был выполнить. Задача может быть описана как подробно, так и кратко, может иметь формальное название или нет. Исходя из этого текста, ты должен понять, что разработчик должен был сделать, его ТЗ.
2. **result** - отчет о проделанной работе, написанный разработчиком. В нем содержится описание проделанной работы над определенной задачей, которое ты должен сравнить с поставленной задачей.

### Instructions
Оцени отчет на основе того, насколько описанная работа выполняет требования задачи, по следующей шкале:

- **5**: Отчет четко указывает, что задача полностью выполнена.  
  *Пример:*  
  - Задача: Разработать daily бота для отчетов.  
  - Отчет: Я спроектировал бота, протестировал его локально, настроил расписания ping'ов разработчиков, запушил в гит, запустил на сервере, и бот сейчас активен и работает.  
  - Оценка: 5  

- **4**: Отчет указывает, что большая часть задачи выполнена, но не вся.  
  *Пример:*  
  - Задача: Поднять базу данных и запустить её на сервере.  
  - Отчет: Я спроектировал БД, построил схему, поднял её локально, жду согласования коллег, чтобы запушить на сервер.  
  - Оценка: 4  

- **3**: Отчет указывает на некоторый прогресс по задаче, но значительные части еще не завершены.  
  *Пример:*  
  - Задача: Реализовать новую функцию с frontend и backend компонентами.  
  - Отчет: Я начал работать над frontend, но еще не приступил к backend.  
  - Оценка: 3  

- **2**: Отчет указывает на минимальный прогресс по задаче.  
  *Пример:*  
  - Задача: Исправить 10 ошибок в системе.  
  - Отчет: Я посмотрел на одну ошибку, но не смог её исправить.  
  - Оценка: 2  

- **1**: Отчет указывает на отсутствие прогресса по задаче или является полностью нерелевантным.  
  *Пример:*  
  - Задача: Обновить документацию для API.  
  - Отчет: Я был занят другими задачами и не добрался до этого.  
  - Оценка: 1  

### Output
Укажи только числовую оценку от 1 до 5.

###Задача: {task}
###Отчет: {result}
###Твоя оценка: 
"""
            )
            prompt = prompt_template.format(task=task, result=result)
            response = self.llm.invoke(prompt, usage_event="task_assessment", team_id=team_id)
            return response.content

        except Exception as e:
            logging.error(f"Ошибка при оценке задачи: {e}")
            return f"❌ Ошибка при оценке задачи: {str(e)}"

    async def task_assessment_async(self, task: str, result: str, team_id: int | None = None) -> str:
        if not self.is_available():
            return "❌ LLM функциональность недоступна. Проверьте настройки API ключей."
        try:
            prompt_template = PromptTemplate(
                input_variables=["task", "result"],
                template="""
                ### Role
                Ты - TeamLead в крупной IT компании. Твой опыт работы на данной позиции более 10 лет, ты обладаешь наиболее авторитетной экспертизой в оценке задач, выполняемых разработчиками.

                ### Task
                Твоя задача - оценивать, насколько отчет разработчика о проделанной работе над определенной задачей соответствует тому, что на самом деле нужно было сделать. Оценить следует по шкале от 1 до 5.

                ### Input
                Тебе на вход будут подаваться две сущности:
                1. **task** - задача, которую разработчик должен был выполнить. Задача может быть описана как подробно, так и кратко, может иметь формальное название или нет. Исходя из этого текста, ты должен понять, что разработчик должен был сделать, его ТЗ.
                2. **result** - отчет о проделанной работе, написанный разработчиком. В нем содержится описание проделанной работы над определенной задачей, которое ты должен сравнить с поставленной задачей.

                ### Instructions
                Оцени отчет на основе того, насколько описанная работа выполняет требования задачи, по следующей шкале:

                - **5**: Отчет четко указывает, что задача полностью выполнена.  
                  *Пример:*  
                  - Задача: Разработать daily бота для отчетов.  
                  - Отчет: Я спроектировал бота, протестировал его локально, настроил расписания ping'ов разработчиков, запушил в гит, запустил на сервере, и бот сейчас активен и работает.  
                  - Оценка: 5  

                - **4**: Отчет указывает, что большая часть задачи выполнена, но не вся.  
                  *Пример:*  
                  - Задача: Поднять базу данных и запустить её на сервере.  
                  - Отчет: Я спроектировал БД, построил схему, поднял её локально, жду согласования коллег, чтобы запушить на сервер.  
                  - Оценка: 4  

                - **3**: Отчет указывает на некоторый прогресс по задаче, но значительные части еще не завершены.  
                  *Пример:*  
                  - Задача: Реализовать новую функцию с frontend и backend компонентами.  
                  - Отчет: Я начал работать над frontend, но еще не приступил к backend.  
                  - Оценка: 3  

                - **2**: Отчет указывает на минимальный прогресс по задаче.  
                  *Пример:*  
                  - Задача: Исправить 10 ошибок в системе.  
                  - Отчет: Я посмотрел на одну ошибку, но не смог её исправить.  
                  - Оценка: 2  

                - **1**: Отчет указывает на отсутствие прогресса по задаче или является полностью нерелевантным.  
                  *Пример:*  
                  - Задача: Обновить документацию для API.  
                  - Отчет: Я был занят другими задачами и не добрался до этого.  
                  - Оценка: 1  

                ### Output
                Укажи только числовую оценку от 1 до 5.

                ###Задача: {task}
                ###Отчет: {result}
                ###Твоя оценка: 
                """
            )
            prompt = prompt_template.format(task=task, result=result)
            return await self._call_llm_api(prompt, usage_event="task_assessment", team_id=team_id, employee_tg_id=None)
        except Exception as e:
            logging.error(f"Ошибка при оценке задачи (async): {e}")
            return f"❌ Ошибка при оценке задачи: {str(e)}"

    def generate_clarifying_questions(
        self,
        name: str,
        role: str,
        answers: Dict,
        questions: List[Dict],
        daily_time: str,
        team_id: Optional[int] = None,
        employee_tg_id: Optional[int] = None,
    ) -> str:
        """Генерация одного уточняющего вопроса по ежедневному отчёту участника."""

        if not self.is_available():
            return "❌ LLM функциональность недоступна. Проверьте настройки API ключей."

        try:
            # Формируем контекст для LLM на основе вопросов и ответов
            context = []

            answers_dict = {item['field']: item['answer'] for item in answers} if isinstance(answers, list) else answers
            for question in questions:
                field = question.get("field")
                if field in answers_dict:
                    # Выбираем текст вопроса с учётом daily_time
                    time_variants = question.get("time_variants", {})
                    question_text = time_variants.get(daily_time, question.get("text", ""))
                    answer = answers_dict.get(field, "")
                    context.append(f"Вопрос ({daily_time}): {question_text}\nОтвет: {answer}")

            # Если нет ответов или вопросов, возвращаем None
            if not context:
                logging.info("LLM модель (Mistral) НЕ БУДЕТ ЗАДАВАТЬ ВОПРОСА")
                return "None"

            # Формируем полный контекст
            context_str = "\n\n".join(context)
            prompt_template = PromptTemplate(
                input_variables=["name", "role", "context"],
                template=(
                    """Вы — аналитик, который помогает выявить потенциальные проблемы в ежедневных отчётах участников команды. На основе предоставленных ответов на вопросы сформулируйте ровно один уточняющий вопрос, который:

                    - Краткий и понятный.
                    - Помогает выявить скрытые или потенциальные блокеры (технические, организационные, коммуникационные).
                    - Если указаны трудности, уточняет их детали (что именно мешает, на каком этапе, какие зависимости).
                    - Если трудностей нет, но есть выполненные задачи, уточняет завершение работы (например, обновлён ли README, отмечено ли на доске, добавлены ли тесты).
                    - Если трудностей нет и задачи планируются, предполагает типичные проблемы и задаёт прикладной вопрос (например, про доступы, окружение, согласования).
                    - Игнорирует упоминания других участников.
                    - Если всё понятно и уточнять нечего, возвращает "None".

                    Данные сотрудника:
                    Имя: {name}
                    Роль: {role}
                    Ответы на вопросы:
                    {context}

                    Вывод: только один вопрос, без пояснений."""
                ),
            )

            prompt = prompt_template.format(
                name=name or "",
                role=role or "",
                context=context_str,
            )

            response = self.llm.invoke(
                prompt,
                usage_event="clarifying_question",
                team_id=team_id,
                employee_tg_id=employee_tg_id,
            )
            return response.content.strip()

        except Exception as e:
            logging.error(f"Ошибка при генерации уточняющего вопроса: {e}")
            return f"❌ Ошибка при генерации уточняющего вопроса: {str(e)}"

    async def generate_clarifying_questions_async(
        self,
        name: str,
        role: str,
        answers: Dict,
        questions: List[Dict],
        daily_time: str,
        team_id: Optional[int] = None,
        employee_tg_id: Optional[int] = None,
    ) -> str:
        if not self.is_available():
            return "❌ LLM функциональность недоступна. Проверьте настройки API ключей."
        try:
            context = []
            answers_dict = {item['field']: item['answer'] for item in answers} if isinstance(answers, list) else answers
            for question in questions:
                field = question.get("field")
                if field in answers_dict:
                    time_variants = question.get("time_variants", {})
                    question_text = time_variants.get(daily_time, question.get("text", ""))
                    answer = answers_dict.get(field, "")
                    context.append(f"Вопрос ({daily_time}): {question_text}\nОтвет: {answer}")
            if not context:
                logging.info("LLM модель (Mistral) НЕ БУДЕТ ЗАДАВАТЬ ВОПРОСА")
                return "None"
            context_str = "\n\n".join(context)
            prompt_template = PromptTemplate(
                input_variables=["name", "role", "context"],
                template=(
                    """Вы — аналитик, который помогает выявить потенциальные проблемы в ежедневных отчётах участников команды. На основе предоставленных ответов на вопросы сформулируйте ровно один уточняющий вопрос, который:

                    - Краткий и понятный.
                    - Помогает выявить скрытые или потенциальные блокеры (технические, организационные, коммуникационные).
                    - Если указаны трудности, уточняет их детали (что именно мешает, на каком этапе, какие зависимости).
                    - Если трудностей нет, но есть выполненные задачи, уточняет завершение работы (например, обновлён ли README, отмечено ли на доске, добавлены ли тесты).
                    - Если трудностей нет и задачи планируются, предполагает типичные проблемы и задаёт прикладной вопрос (например, про доступы, окружение, согласования).
                    - Игнорирует упоминания других участников.
                    - Если всё понятно и уточнять нечего, возвращает "None".

                    Данные сотрудника:
                    Имя: {name}
                    Роль: {role}
                    Ответы на вопросы:
                    {context}

                    Вывод: только один вопрос, без пояснений."""
                ),
            )
            prompt = prompt_template.format(name=name or "", role=role or "", context=context_str)
            return await self._call_llm_api(prompt, usage_event="clarifying_question", team_id=team_id, employee_tg_id=employee_tg_id)
        except Exception as e:
            logging.error(f"Ошибка при генерации уточняющего вопроса (async): {e}")
            return f"❌ Ошибка при генерации уточняющего вопроса: {str(e)}"

    async def analyze_qa_report(self, qa_report: Dict, target_developer_info: Dict) -> Dict:
            """
            Анализ QA отчёта и генерация уточняющих вопросов

            Args:
                qa_report: Словарь с информацией об отчёте
                target_developer_info: Информация о разработчике

            Returns:
                Dict с анализом и уточняющими вопросами
            """
            if not self.is_available():
                return {
                    "success": False,
                    "error": "LLM функциональность недоступна",
                    "clarifying_questions": []
                }

            try:
                # Формируем промпт для анализа QA отчёта
                prompt_template = PromptTemplate(
                    input_variables=["report_text", "commit_link", "developer_name", "developer_role"],
                    template='''
    ### Role
    Ты - опытный тимлид и QA менеджер с 10+ лет опыта. Твоя задача - анализировать отчёты QA об ошибках и помогать улучшить их качество.

    ### Task
    Проанализируй отчёт QA об ошибке и сформулируй 1-3 уточняющих вопроса, которые помогут:
    1. Улучшить ясность описания проблемы
    2. Уточнить шаги воспроизведения
    3. Выявить потенциальные зависимости или блокеры
    4. Предложить возможные решения или альтернативные подходы

    ### Input
    Отчёт QA:
    {report_text}

    Ссылка на коммит/файл: {commit_link}

    Разработчик:
    Имя: {developer_name}
    Роль: {developer_role}

    ### Instructions
    Сформулируй вопросы по следующим критериям:
    1. **Ясность**: Поможет ли вопрос уточнить неясные моменты в описании?
    2. **Воспроизводимость**: Поможет ли вопрос уточнить шаги воспроизведения?
    3. **Контекст**: Поможет ли вопрос выявить скрытые зависимости или окружение?
    4. **Решение**: Поможет ли вопрос предложить лучшие подходы к решению?

    ### Output Format
    Верни ответ в формате JSON:
    {{
      "analysis": "краткий анализ отчёта (1-2 предложения)",
      "clarifying_questions": [
        {{
          "question": "текст вопроса 1",
          "category": "ясность/воспроизводимость/контекст/решение"
        }},
        {{
          "question": "текст вопроса 2",
          "category": "ясность/воспроизводимость/контекст/решение"
        }}
      ],
      "improvement_suggestions": "краткие предложения по улучшению отчёта"
    }}

    Если отчёт идеален и не требует уточнений, верни пустой список clarifying_questions.
    '''
                )

                prompt = prompt_template.format(
                    report_text=qa_report.get('report_text', ''),
                    commit_link=qa_report.get('commit_link', 'нет'),
                    developer_name=target_developer_info.get('full_name', 'Разработчик'),
                    developer_role=target_developer_info.get('role', 'разработчик')
                )

                # Вызываем LLM
                response = await self._call_llm_api(
                    prompt,
                    usage_event="qa_report_analysis",
                    team_id=qa_report.get('team_id'),
                    employee_tg_id=qa_report.get('reporter_tg_id')
                )

                # Парсим JSON ответ
                import json
                try:
                    result = json.loads(response)
                    return {
                        "success": True,
                        "analysis": result.get("analysis", ""),
                        "clarifying_questions": result.get("clarifying_questions", []),
                        "improvement_suggestions": result.get("improvement_suggestions", ""),
                        "raw_response": response
                    }
                except json.JSONDecodeError:
                    # Если не JSON, возвращаем как есть
                    return {
                        "success": True,
                        "analysis": response,
                        "clarifying_questions": [],
                        "improvement_suggestions": "",
                        "raw_response": response
                    }

            except Exception as e:
                    logging.error(f"Ошибка при анализе QA отчёта: {e}")
                    return {
                    "success": False,
                    "error": str(e),
                    "clarifying_questions": []
                    }


# Глобальный экземпляр LLM процессора
llm_processor = LLMProcessor()