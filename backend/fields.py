LARIMIT_URL = "https://www.larimit.com/assessment/"

# Decided from the photo. "heading" is the section title on the LaRiMiT page.
AI_FIELDS = {
    "movement_type": {
        "heading": "Type of movement",
        "label": "Type of movement",
        "options": ["Fall", "Topple", "Slide", "Spread", "Flow"],
        "hint": "Fall = rock falling/bouncing from a steep cliff; Topple = blocks tilting forward; "
                "Slide = mass moving along a failure surface (scarp and displaced body); "
                "Spread = liquefaction/lateral spreading; Flow = fluid-like mud or debris.",
    },
    "material": {
        "heading": "Material",
        "label": "Material",
        "options": ["Earth", "Debris", "Rock"],
        "hint": "Earth = 80% or more fine particles under 2 mm (soil); "
                "Debris = 20-80% coarse particles over 2 mm mixed with fines; "
                "Rock = hard intact rock mass.",
    },
        "analysis": {
        "heading": "Type of analysis",
        "label": "Type of analysis",
        "options": ["Triggering", "Runout", "Triggering/Runout"],
        "hint": "If a landslide has clearly already happened in the photo (visible scarp, "
                "displaced soil, rock or debris), choose 'Runout'. If no landslide has happened "
                "yet but the slope looks unstable (cracks, steep cut slope, erosion), choose "
                "'Triggering'. If unclear or both apply, choose 'Triggering/Runout'.",
    },
    "rate": {
        "heading": "Rate of movement",
        "label": "Rate of movement",
        "options": ["Moderate to fast", "Slow", "Very slow", "Extremely slow",
                    "Not relevant/Not sure"],
        "hint": "Judge from visible evidence only. Fresh debris flow or rockfall means "
                "'Moderate to fast'. Cracks, tilted trees or poles, or bulging ground mean "
                "'Slow' or 'Very slow'. If no evidence of movement speed is visible, "
                "choose 'Not relevant/Not sure'.",
    },
    "depth": {
        "heading": "Depth of movement",
        "label": "Depth of movement",
        "options": ["Surficial (< 0.5 m)", "Shallow (0.5 to 3 m)", "Medium (3 to 8 m)",
                    "Deep (8 to 15 m)", "Very deep (> 15 m)", "Not relevant/Not sure"],
        "hint": "Estimate the thickness of the moved mass from the visible scarp or slip surface. "
                "Use 'Not relevant/Not sure' if it cannot be judged.",
    },
    "surface_water": {
        "heading": "Surface water",
        "label": "Surface water",
        "options": ["Rain", "Snowmelt", "Localized", "Stream", "Torrent", "River",
                    "Not relevant/Not sure"],
        "hint": "Choose what is visible: a stream, river or torrent channel, localized ponding, "
                "snow, or wet rainy conditions. Use 'Not relevant/Not sure' if no water is visible.",
    },
}

# Decided from rainfall at the photo's GPS location and date
RAIN_FIELDS = {
    "groundwater": {
        "heading": "Groundwater",
        "label": "Groundwater",
        "options": ["Artesian", "High", "Low", "Absent", "Not relevant/Not sure"],
    },
}

# Always the same answer
FIXED_FIELDS ={}