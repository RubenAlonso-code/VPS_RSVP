"""The synthetic calibration passage set (F5-01, ADR 0028 D2).

Short deterministic fixtures the calibration trials render: platform content, not user documents,
so they ship in code and need no storage rows. Each language entry keeps its own passages; an
unsupported language falls back to English and says so — the client can label the fallback instead
of pretending the profile is language-matched.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class CalibrationPassage(BaseModel):
    """One short reading passage with a stable id the trial result can reference."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    passage_id: str
    language: str
    title: str
    text: str


_EN = (
    CalibrationPassage(
        passage_id="en-city-01",
        language="en",
        title="Morning commute",
        text=(
            "The morning train arrived four minutes late, and the platform filled with people "
            "who had already decided not to mind. A woman read a novel with a cracked spine; a "
            "student rehearsed a presentation under his breath; the coffee stand sold its last "
            "cinnamon roll. By the second stop the carriage had settled into its usual silence, "
            "broken only by the soft chime that announced each station and the rustle of a "
            "newspaper nobody would finish."
        ),
    ),
    CalibrationPassage(
        passage_id="en-lighthouse-01",
        language="en",
        title="The lighthouse keeper",
        text=(
            "Every evening the keeper climbed the spiral stairs with a lantern in one hand and a "
            "logbook in the other. The lamps had long since been electrified, but the logbook "
            "remained: weather, ships sighted, hours of darkness, the small honest details of a "
            "job that had not changed as much as the machinery around it. On stormy nights the "
            "beam swept the water like a slow searchlight, and the keeper counted the seconds "
            "between flashes to reassure himself the rotation was true."
        ),
    ),
    CalibrationPassage(
        passage_id="en-market-01",
        language="en",
        title="The Saturday market",
        text=(
            "The market opened at seven, when the vans were still backing into the square and "
            "the fishmonger argued cheerfully about parking. Stalls went up in a practiced order: "
            "canvas first, crates second, produce last, arranged with a care that the noon crowds "
            "would never notice. Bread sold out before ten; the cheese seller saved a wedge for a "
            "regular customer who always arrived too late; and by three the square was swept, the "
            "canvas folded, and the whole performance had left no trace but a few cabbage leaves."
        ),
    ),
)

_ES = (
    CalibrationPassage(
        passage_id="es-ciudad-01",
        language="es",
        title="El tranvía de la mañana",
        text=(
            "El tranvía llegó con cuatro minutos de retraso y el andén se llenó de gente que ya "
            "había decidido no molestarle. Una mujer leía una novela con el lomo roto; un estudiante "
            "ensayaba en voz baja una presentación; el puesto de café vendía su último rollito de "
            "canela. En la segunda parada el vagón volvió a su silencio habitual, roto solo por la "
            "campanilla que anunciaba cada estación y el crujido de un periódico que nadie terminaría."
        ),
    ),
    CalibrationPassage(
        passage_id="es-faro-01",
        language="es",
        title="El farero",
        text=(
            "Cada atardecer el farero subía la escalera de caracol con una linterna en una mano y "
            "un cuaderno de bitácora en la otra. Las lámparas llevaban años electrificadas, pero el "
            "cuaderno seguía: el tiempo, los barcos avistados, las horas de oscuridad, esos detalles "
            "honrados de un oficio que había cambiado menos que la maquinaria a su alrededor. En las "
            "noches de tormenta el haz barría el agua como un reflector lento, y el farero contaba "
            "los segundos entre destellos para confirmar que la rotación era exacta."
        ),
    ),
    CalibrationPassage(
        passage_id="es-mercado-01",
        language="es",
        title="El mercado del sábado",
        text=(
            "El mercado abría a las siete, cuando las furgonetas aún maniobraban en la plaza y el "
            "pescadero discutía amistosamente por el aparcamiento. Los puestos se montaban en un "
            "orden ensayado: primero la lona, después las cajas, al final la fruta, colocada con un "
            "esmero que el mediodía no agradecería nunca. El pan se agotaba antes de las diez; la "
            "quesera guardaba una cuña para una clienta que llegaba siempre tarde; y hacia las tres "
            "la barra barría la plaza, la lona se plegaba y de todo aquello no quedaba señal salvo "
            "unas hojas de col."
        ),
    ),
)

# An unsupported language falls back to English; the caller says so, the profile never pretends.
FALLBACK_LANGUAGE = "en"

_PASSAGES: dict[str, tuple[CalibrationPassage, ...]] = {"en": _EN, "es": _ES}


def passages_for(language: str) -> tuple[CalibrationPassage, ...]:
    """The passage set for a language, or the English fallback when none exists."""
    return _PASSAGES.get(language.lower(), _PASSAGES[FALLBACK_LANGUAGE])


def has_passages(language: str) -> bool:
    """Whether the language has its own passage set (False means the caller will get the fallback)."""
    return language.lower() in _PASSAGES


__all__ = ["FALLBACK_LANGUAGE", "CalibrationPassage", "has_passages", "passages_for"]
