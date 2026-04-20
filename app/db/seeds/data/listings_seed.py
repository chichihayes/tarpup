"""Lagos activity listing seed data for Tarpspace manager-clone POC.

Main characters get specific listings that create the exact
scenario we designed - same activity, different Lagos areas,
different availability - to test the full manager-clone flow
including De Bruyne and Ozil translation agents.
"""

# -- MAIN CHARACTER LISTINGS -------------------------------------------
# These are explicit. They are assigned directly to Jordan, Alex,
# Sam and Chidi. They are designed to create interesting negotiation
# scenarios - similar enough to match, different enough to surface gaps.

MAIN_CHARACTER_LISTINGS = {
    "jordan": {
        "activity": "5-a-side football",
        "activity_category": "sports",
        "skill_level": "intermediate",
        "availability": ["weekends", "sunday_mornings"],
        "location": "Victoria Island, Lagos",
        "location_type": "in_person",
        "vibe": "casual",
        "about": (
            "Casual 5-a-side footballer based on Victoria Island. "
            "Sunday mornings are my regular slot - usually around "
            "Onikan or Tafawa Balewa Square area. Intermediate level, "
            "been playing for about 4 years. Looking for consistent "
            "partners or a group to join. Relaxed vibe, no pressure."
        ),
    },
    "alex": {
        "activity": "5-a-side football",
        "activity_category": "sports",
        "skill_level": "intermediate",
        "availability": ["weekends", "sunday_mornings"],
        "location": "Ikeja, Lagos",
        "location_type": "in_person",
        "vibe": "casual",
        "about": (
            "Sunday morning footballer based in Ikeja. "
            "Usually play around the Ikeja City Mall pitch or "
            "Agidingbi area. Intermediate level, 5 years playing. "
            "Looking for a regular partner or small group - "
            "casual, consistent, good energy."
        ),
    },
    "sam": {
        "activity": "5-a-side football",
        "activity_category": "sports",
        "skill_level": "beginner",
        "availability": ["weekends", "saturday_evenings"],
        "location": "Lekki, Lagos",
        "location_type": "in_person",
        "vibe": "social",
        "about": (
            "Just getting into 5-a-side football. Saturday evenings "
            "work best for me around Lekki Phase 1. Beginner level - "
            "been playing casually for about 6 months. "
            "Looking for patient partners who enjoy the social side "
            "as much as the game itself."
        ),
    },
    "chidi": {
        "activity": "5-a-side football",
        "activity_category": "sports",
        "skill_level": "intermediate",
        "availability": ["weekends", "saturday_evenings"],
        "location": "Surulere, Lagos",
        "location_type": "in_person",
        "vibe": "competitive",
        "about": (
            "Serious 5-a-side player in Surulere. Saturday evenings "
            "at the National Stadium area or Teslim Balogun. "
            "Intermediate-to-advanced, been playing 8 years. "
            "Competitive style - looking for players who want to "
            "push their game, not just kick around."
        ),
    },
}

# -- GENERAL LISTINGS POOL ---------------------------------------------
# Used for all other 26 users. Spread across categories and Lagos areas.

CATEGORY_LISTINGS = {
    "sports": [
        {
            "activity": "5-a-side football",
            "activity_category": "sports",
            "skill_level": "intermediate",
            "availability": ["weekends"],
            "location": "Gbagada, Lagos",
            "location_type": "in_person",
            "vibe": "social",
            "about": (
                "Weekend 5-a-side in Gbagada with a rotating friendly group. "
                "Sunday sessions, intermediate level. Open to new players "
                "who want consistent weekly play in a relaxed setting."
            ),
        },
        {
            "activity": "tennis hitting partner",
            "activity_category": "sports",
            "skill_level": "beginner",
            "availability": ["weekday_evenings"],
            "location": "Ikoyi, Lagos",
            "location_type": "in_person",
            "vibe": "casual",
            "about": (
                "Recently started tennis and looking for a patient rally "
                "partner after work. Ikoyi Club courts preferred. "
                "Beginner level - drills and short sets."
            ),
        },
        {
            "activity": "basketball half-court",
            "activity_category": "sports",
            "skill_level": "advanced",
            "availability": ["weekday_evenings"],
            "location": "Yaba, Lagos",
            "location_type": "in_person",
            "vibe": "competitive",
            "about": (
                "Evening half-court basketball in Yaba. Fast pace, "
                "structured pickup rules. Looking for players comfortable "
                "with high tempo and sharp decision making."
            ),
        },
        {
            "activity": "swimming training partner",
            "activity_category": "sports",
            "skill_level": "intermediate",
            "availability": ["weekday_mornings"],
            "location": "Victoria Island, Lagos",
            "location_type": "in_person",
            "vibe": "focused",
            "about": (
                "Lap swim sessions at the VI pool with structured intervals "
                "and endurance goals. Looking for an accountability partner "
                "for consistent early morning sessions."
            ),
        },
        {
            "activity": "table tennis",
            "activity_category": "sports",
            "skill_level": "beginner",
            "availability": ["weekday_evenings", "flexible"],
            "location": "Surulere, Lagos",
            "location_type": "in_person",
            "vibe": "casual",
            "about": (
                "Friendly table tennis sessions at a local club in Surulere. "
                "Learning spins and placement. Looking for a regular partner "
                "who enjoys steady evening play."
            ),
        },
        {
            "activity": "badminton singles",
            "activity_category": "sports",
            "skill_level": "intermediate",
            "availability": ["weekends"],
            "location": "Lekki, Lagos",
            "location_type": "in_person",
            "vibe": "competitive",
            "about": (
                "Singles badminton on weekends in Lekki. Footwork routines "
                "and tactical point play. Seeking a consistent partner "
                "who enjoys focused rallies."
            ),
        },
        {
            "activity": "cycling partner",
            "activity_category": "sports",
            "skill_level": "intermediate",
            "availability": ["weekday_mornings"],
            "location": "Ajah, Lagos",
            "location_type": "in_person",
            "vibe": "focused",
            "about": (
                "Early morning road cycling around Ajah and Sangotedo. "
                "Tempo blocks and recovery segments. Looking for someone "
                "consistent who tracks progress."
            ),
        },
        {
            "activity": "volleyball beach",
            "activity_category": "sports",
            "skill_level": "beginner",
            "availability": ["weekends"],
            "location": "Lekki Phase 1, Lagos",
            "location_type": "in_person",
            "vibe": "social",
            "about": (
                "Weekend beach volleyball at Elegushi. Drills and mini-games "
                "to improve passing and serve receive. Good match for "
                "beginners who want skill growth and a relaxed group."
            ),
        },
        {
            "activity": "running 5k training",
            "activity_category": "sports",
            "skill_level": "beginner",
            "availability": ["weekday_mornings"],
            "location": "Festac, Lagos",
            "location_type": "in_person",
            "vibe": "focused",
            "about": (
                "Training toward a first 5k from Festac area. "
                "Gradual interval plan with accountability check-ins. "
                "Looking for a morning partner who can keep early consistency."
            ),
        },
        {
            "activity": "chess partner",
            "activity_category": "sports",
            "skill_level": "intermediate",
            "availability": ["flexible"],
            "location": "Apapa, Lagos",
            "location_type": "either",
            "vibe": "focused",
            "about": (
                "Weekly chess sessions with annotated reviews and opening "
                "exploration. Open to online boards or in-person at a "
                "coffee shop in Apapa for practical game improvement."
            ),
        },
    ],
    "music": [
        {
            "activity": "guitar jam sessions",
            "activity_category": "music",
            "skill_level": "advanced",
            "availability": ["weekends"],
            "location": "Yaba, Lagos",
            "location_type": "in_person",
            "vibe": "social",
            "about": (
                "Blues and Afrobeats guitar jam in a home studio in Yaba. "
                "Looking for rhythm or lead players who enjoy improvisation "
                "and collaborative ideas."
            ),
        },
        {
            "activity": "piano practice partner",
            "activity_category": "music",
            "skill_level": "intermediate",
            "availability": ["weekday_evenings"],
            "location": "Ikoyi, Lagos",
            "location_type": "in_person",
            "vibe": "focused",
            "about": (
                "Working through duet and solo arrangements. "
                "Seeking a dependable partner for weekly rehearsals "
                "and occasional recital goals in Ikoyi."
            ),
        },
        {
            "activity": "vocal harmony practice",
            "activity_category": "music",
            "skill_level": "beginner",
            "availability": ["flexible"],
            "location": "Lagos",
            "location_type": "online",
            "vibe": "casual",
            "about": (
                "Small vocal practice focused on breathing, pitch matching, "
                "and harmony blending. Online format for flexible scheduling."
            ),
        },
        {
            "activity": "afrobeats production collab",
            "activity_category": "music",
            "skill_level": "intermediate",
            "availability": ["weekends", "flexible"],
            "location": "Surulere, Lagos",
            "location_type": "either",
            "vibe": "social",
            "about": (
                "Looking for a producer or vocalist to collaborate on "
                "Afrobeats tracks. Home studio in Surulere. "
                "Open to online sessions too."
            ),
        },
        {
            "activity": "music theory study group",
            "activity_category": "music",
            "skill_level": "beginner",
            "availability": ["weekday_evenings"],
            "location": "Lagos",
            "location_type": "online",
            "vibe": "focused",
            "about": (
                "Structured study sessions on harmony, chord substitutions, "
                "and ear training drills. Great for learners balancing "
                "practical playing with deeper theory."
            ),
        },
    ],
    "fitness": [
        {
            "activity": "weekend yoga flow",
            "activity_category": "fitness",
            "skill_level": "intermediate",
            "availability": ["weekends"],
            "location": "Victoria Island, Lagos",
            "location_type": "in_person",
            "vibe": "casual",
            "about": (
                "Outdoor yoga flow sessions with mobility work and "
                "breath-led pacing on VI. Great for anyone seeking calm "
                "weekend movement and a shared routine."
            ),
        },
        {
            "activity": "strength training partner",
            "activity_category": "fitness",
            "skill_level": "advanced",
            "availability": ["weekday_evenings"],
            "location": "Ikeja, Lagos",
            "location_type": "in_person",
            "vibe": "focused",
            "about": (
                "Gym sessions in Ikeja built around progressive overload, "
                "form cues, and set tracking. Looking for a dedicated "
                "partner to stay consistent and motivated."
            ),
        },
        {
            "activity": "calisthenics park workouts",
            "activity_category": "fitness",
            "skill_level": "intermediate",
            "availability": ["weekday_mornings"],
            "location": "Gbagada, Lagos",
            "location_type": "in_person",
            "vibe": "focused",
            "about": (
                "Bodyweight training sessions in Gbagada park combining "
                "pull-up progressions and mobility drills. Perfect for "
                "someone who prefers outdoor training."
            ),
        },
        {
            "activity": "dance cardio sessions",
            "activity_category": "fitness",
            "skill_level": "beginner",
            "availability": ["weekday_evenings"],
            "location": "Lagos",
            "location_type": "online",
            "vibe": "social",
            "about": (
                "Fun dance-cardio sessions with playlist-based routines "
                "and low pressure pacing. Online format makes it easy "
                "to join after work consistently."
            ),
        },
        {
            "activity": "boxing conditioning",
            "activity_category": "fitness",
            "skill_level": "advanced",
            "availability": ["weekday_evenings"],
            "location": "Surulere, Lagos",
            "location_type": "in_person",
            "vibe": "competitive",
            "about": (
                "Conditioning-heavy boxing workouts in Surulere with "
                "mitt drills and cardio rounds. Looking for a partner "
                "who likes high effort and measured performance goals."
            ),
        },
    ],
    "games": [
        {
            "activity": "chess partner",
            "activity_category": "games",
            "skill_level": "intermediate",
            "availability": ["flexible"],
            "location": "Lagos",
            "location_type": "either",
            "vibe": "focused",
            "about": (
                "Weekly chess sessions with annotated reviews and opening "
                "exploration. Open to online or in-person at a coffee shop. "
                "Intermediate level, consistent improvement focus."
            ),
        },
        {
            "activity": "board game night",
            "activity_category": "games",
            "skill_level": "beginner",
            "availability": ["weekends"],
            "location": "Lekki, Lagos",
            "location_type": "in_person",
            "vibe": "social",
            "about": (
                "Casual board game nights in Lekki featuring strategy and "
                "cooperative titles. Looking for friendly players for "
                "consistent weekend gatherings."
            ),
        },
        {
            "activity": "online chess",
            "activity_category": "games",
            "skill_level": "advanced",
            "availability": ["flexible"],
            "location": "Lagos",
            "location_type": "online",
            "vibe": "competitive",
            "about": (
                "Serious online chess with post-game analysis and "
                "opening preparation. Looking for a dedicated partner "
                "for weekly competitive games and review sessions."
            ),
        },
        {
            "activity": "scrabble strategy meetup",
            "activity_category": "games",
            "skill_level": "intermediate",
            "availability": ["weekends"],
            "location": "Ajah, Lagos",
            "location_type": "in_person",
            "vibe": "focused",
            "about": (
                "Word-game meetup in Ajah mixing friendly scrabble rounds "
                "with strategy sharing. Perfect for language lovers "
                "seeking regular mental challenge."
            ),
        },
        {
            "activity": "tabletop roleplaying",
            "activity_category": "games",
            "skill_level": "beginner",
            "availability": ["weekends"],
            "location": "Yaba, Lagos",
            "location_type": "in_person",
            "vibe": "social",
            "about": (
                "Narrative tabletop sessions in Yaba with collaborative "
                "storytelling and balanced pacing. Seeking one more "
                "reliable player for weekly campaign continuity."
            ),
        },
    ],
    "education": [
        {
            "activity": "python study group",
            "activity_category": "education",
            "skill_level": "beginner",
            "availability": ["flexible"],
            "location": "Lagos",
            "location_type": "either",
            "vibe": "focused",
            "about": (
                "Python study sessions on data structures and debugging "
                "habits with shared exercises. Open to online or "
                "in-person meetings based on schedules."
            ),
        },
        {
            "activity": "public speaking drills",
            "activity_category": "education",
            "skill_level": "intermediate",
            "availability": ["weekday_mornings"],
            "location": "Victoria Island, Lagos",
            "location_type": "in_person",
            "vibe": "focused",
            "about": (
                "Practice short speeches, pacing, and feedback loops "
                "on VI. Looking for a partner interested in steady "
                "communication growth and weekly accountability."
            ),
        },
        {
            "activity": "book discussion club",
            "activity_category": "education",
            "skill_level": "beginner",
            "availability": ["weekends"],
            "location": "Ikoyi, Lagos",
            "location_type": "in_person",
            "vibe": "social",
            "about": (
                "Small reading club in Ikoyi discussing one chapter set "
                "each week. Great for people who want consistent "
                "reflection and thoughtful dialogue."
            ),
        },
        {
            "activity": "french conversation exchange",
            "activity_category": "education",
            "skill_level": "beginner",
            "availability": ["weekday_evenings"],
            "location": "Lagos",
            "location_type": "online",
            "vibe": "casual",
            "about": (
                "Weekly French conversation practice focused on confidence "
                "and practical speaking. Looking for a consistent partner "
                "to alternate language support online."
            ),
        },
        {
            "activity": "data analytics project partner",
            "activity_category": "education",
            "skill_level": "intermediate",
            "availability": ["weekends"],
            "location": "Lagos",
            "location_type": "either",
            "vibe": "focused",
            "about": (
                "Collaborative analytics mini-projects with shared notebooks "
                "and weekly milestones. Suitable for learners building "
                "practical portfolio-ready case work."
            ),
        },
    ],
    "food": [
        {
            "activity": "home cooking exchange",
            "activity_category": "food",
            "skill_level": "beginner",
            "availability": ["weekends"],
            "location": "Gbagada, Lagos",
            "location_type": "in_person",
            "vibe": "social",
            "about": (
                "Home cooking exchange in Gbagada rotating simple Nigerian "
                "and continental recipes. Great for beginners wanting "
                "hands-on confidence and fun shared meals."
            ),
        },
        {
            "activity": "meal prep accountability",
            "activity_category": "food",
            "skill_level": "intermediate",
            "availability": ["weekday_evenings"],
            "location": "Lagos",
            "location_type": "either",
            "vibe": "focused",
            "about": (
                "Weekly meal-prep planning with shared grocery lists "
                "and nutrition goals. Online planning plus optional "
                "in-person prep sessions."
            ),
        },
        {
            "activity": "restaurant exploration",
            "activity_category": "food",
            "skill_level": "beginner",
            "availability": ["weekends"],
            "location": "Lagos Island, Lagos",
            "location_type": "in_person",
            "vibe": "casual",
            "about": (
                "Explore Lagos Island restaurants and share notes on "
                "dishes and service. Looking for a friendly weekend "
                "food partner who enjoys variety and good conversation."
            ),
        },
        {
            "activity": "baking partner",
            "activity_category": "food",
            "skill_level": "intermediate",
            "availability": ["weekends"],
            "location": "Magodo, Lagos",
            "location_type": "in_person",
            "vibe": "social",
            "about": (
                "Weekend baking sessions in Magodo for breads and "
                "Nigerian pastries. Looking for someone who enjoys "
                "iterative practice and honest tasting feedback."
            ),
        },
        {
            "activity": "international cuisine night",
            "activity_category": "food",
            "skill_level": "intermediate",
            "availability": ["flexible"],
            "location": "Maryland, Lagos",
            "location_type": "in_person",
            "vibe": "social",
            "about": (
                "Cook a different regional dish each session in Maryland "
                "and discuss cultural context. Seeking someone curious "
                "about flavors and collaborative kitchen planning."
            ),
        },
    ],
    "arts": [
        {
            "activity": "watercolour painting group",
            "activity_category": "arts",
            "skill_level": "beginner",
            "availability": ["weekends"],
            "location": "Yaba, Lagos",
            "location_type": "in_person",
            "vibe": "casual",
            "about": (
                "Weekend watercolour sessions in Yaba for beginners. "
                "Relaxed pace, no pressure. Looking for someone who "
                "wants to explore painting and creative expression."
            ),
        },
        {
            "activity": "photography walk partner",
            "activity_category": "arts",
            "skill_level": "intermediate",
            "availability": ["weekends"],
            "location": "Lagos Island, Lagos",
            "location_type": "in_person",
            "vibe": "social",
            "about": (
                "Street and documentary photography walks on Lagos Island. "
                "Looking for a partner with similar interest in capturing "
                "everyday Lagos life and architecture."
            ),
        },
        {
            "activity": "creative writing circle",
            "activity_category": "arts",
            "skill_level": "beginner",
            "availability": ["weekday_evenings"],
            "location": "Lagos",
            "location_type": "online",
            "vibe": "focused",
            "about": (
                "Online creative writing circle with weekly prompts and "
                "constructive feedback rounds. Great for beginners who "
                "want to build a consistent writing habit."
            ),
        },
    ],
    "tech": [
        {
            "activity": "side project collab",
            "activity_category": "tech",
            "skill_level": "intermediate",
            "availability": ["weekends", "flexible"],
            "location": "Lagos",
            "location_type": "either",
            "vibe": "focused",
            "about": (
                "Looking for a technical co-builder for a weekend side "
                "project. Lagos-based preferred but open to remote. "
                "Backend or fullstack focus, Python or TypeScript."
            ),
        },
        {
            "activity": "hackathon team partner",
            "activity_category": "tech",
            "skill_level": "advanced",
            "availability": ["flexible"],
            "location": "Lagos",
            "location_type": "either",
            "vibe": "competitive",
            "about": (
                "Looking for sharp builders to join hackathon teams. "
                "Product thinking plus strong execution. Open to any "
                "stack but especially interested in AI applications."
            ),
        },
    ],
}
