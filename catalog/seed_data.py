
"""
Demonstration catalogue dataset for TaskFlow.

Define realistic career development services for
the academic ACG Career Services application.

Service prices are simulated. These records do not
represent confirmed event bookings or official fees.
"""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class SubcategorySeed:
    """Define a catalogue subcategory."""

    name: str
    slug: str
    parent_slug: str
    description: str


@dataclass(frozen=True)
class ServiceSeed:
    """Define a career service for catalogue population."""

    name: str
    slug: str
    category_slug: str
    description: str
    target_audience: str
    delivery_format: str
    duration_minutes: int
    price: Decimal = Decimal("0.00")

    @property
    def image_filename(self):
        """Provide a consistent service image filename."""

        return f"{self.slug}.jpg"


# Preserve the existing top-level category records.
EXPECTED_PARENT_CATEGORIES = (
    "career-workshops",
    "career-advising",
    "employer-events",
)


# Preserve the existing workshop and its relationships.
EXISTING_SERVICE_SLUG = "cv-writing-workshop"
EXISTING_SERVICE_CATEGORY = "application-preparation"


# =========================================================
# SUBCATEGORY DEFINITIONS
# =========================================================

SUBCATEGORIES = (

    # Career Workshops

    SubcategorySeed(
        name="Application Preparation",
        slug="application-preparation",
        parent_slug="career-workshops",
        description=(
            "Practical guidance for preparing effective "
            "CVs, cover letters and professional profiles."
        ),
    ),

    SubcategorySeed(
        name="Interview Skills",
        slug="interview-skills",
        parent_slug="career-workshops",
        description=(
            "Develop confidence in interviews, assessment "
            "centres and employment negotiations."
        ),
    ),

    SubcategorySeed(
        name="Professional Development",
        slug="professional-development",
        parent_slug="career-workshops",
        description=(
            "Strengthen transferable skills for professional "
            "success and workplace communication."
        ),
    ),

    # Career Advising

    SubcategorySeed(
        name="Individual Career Guidance",
        slug="individual-career-guidance",
        parent_slug="career-advising",
        description=(
            "Personalized guidance for career exploration, "
            "decision-making and professional planning."
        ),
    ),

    SubcategorySeed(
        name="Application Review",
        slug="application-review",
        parent_slug="career-advising",
        description=(
            "Individual feedback on employment applications "
            "and interview performance."
        ),
    ),

    SubcategorySeed(
        name="Further Studies and Internships",
        slug="further-studies-internships",
        parent_slug="career-advising",
        description=(
            "Guidance on internship opportunities, postgraduate "
            "education and academic progression."
        ),
    ),

    # Employer Events

    SubcategorySeed(
        name="Recruitment Events",
        slug="recruitment-events",
        parent_slug="employer-events",
        description=(
            "Connect with employers and discover graduate "
            "employment and recruitment opportunities."
        ),
    ),

    SubcategorySeed(
        name="Employer Networking",
        slug="employer-networking",
        parent_slug="employer-events",
        description=(
            "Build professional connections through employer "
            "meetings and industry networking activities."
        ),
    ),

    SubcategorySeed(
        name="Industry Insights",
        slug="industry-insights",
        parent_slug="employer-events",
        description=(
            "Explore industries, organizational cultures "
            "and emerging professional opportunities."
        ),
    ),
)


# =========================================================
# CAREER SERVICE DEFINITIONS
# =========================================================

SERVICES = (

    # -----------------------------------------------------
    # Career Workshops - Application Preparation
    # The existing CV Writing Workshop is preserved.
    # -----------------------------------------------------

    ServiceSeed(
        name="Cover Letter Writing Workshop",
        slug="cover-letter-writing-workshop",
        category_slug="application-preparation",
        description=(
            "Learn how to develop persuasive, tailored cover "
            "letters that connect your academic background, "
            "professional strengths and experience with the "
            "requirements of a specific employment opportunity. "
            "Participants will practise structuring applications "
            "and communicating their suitability to employers."
        ),
        target_audience="Undergraduate students and recent graduates",
        delivery_format="in_person",
        duration_minutes=90,
    ),

    ServiceSeed(
        name="LinkedIn Profile Optimization",
        slug="linkedin-profile-optimization",
        category_slug="application-preparation",
        description=(
            "Develop a professional LinkedIn presence that "
            "effectively communicates your education, skills "
            "and achievements. Learn how to improve profile "
            "visibility, build a relevant professional network "
            "and approach career opportunities strategically."
        ),
        target_audience="Students and recent graduates",
        delivery_format="hybrid",
        duration_minutes=90,
    ),

    # -----------------------------------------------------
    # Career Workshops - Interview Skills
    # -----------------------------------------------------

    ServiceSeed(
        name="Interview Preparation Workshop",
        slug="interview-preparation-workshop",
        category_slug="interview-skills",
        description=(
            "Prepare for employment interviews through practical "
            "exercises covering behavioural questions, employer "
            "research, professional presentation and structured "
            "responses using the STAR method. Develop confidence "
            "in communicating your experience and capabilities."
        ),
        target_audience="Students preparing for employment interviews",
        delivery_format="in_person",
        duration_minutes=120,
    ),

    ServiceSeed(
        name="Assessment Centre Preparation",
        slug="assessment-centre-preparation",
        category_slug="interview-skills",
        description=(
            "Explore common graduate assessment centre activities, "
            "including group exercises, case studies, presentations "
            "and problem-solving tasks. Practise demonstrating "
            "teamwork, leadership and analytical thinking in "
            "simulated recruitment scenarios."
        ),
        target_audience="Final-year students and recent graduates",
        delivery_format="in_person",
        duration_minutes=150,
        price=Decimal("15.00"),
    ),

    ServiceSeed(
        name="Salary Negotiation Workshop",
        slug="salary-negotiation-workshop",
        category_slug="interview-skills",
        description=(
            "Learn how to evaluate employment offers, research "
            "compensation expectations and communicate professional "
            "value during salary negotiations. Explore strategies "
            "for discussing benefits, responsibilities and "
            "career development opportunities."
        ),
        target_audience="Final-year students and recent graduates",
        delivery_format="online",
        duration_minutes=90,
    ),

    # -----------------------------------------------------
    # Career Workshops - Professional Development
    # -----------------------------------------------------

    ServiceSeed(
        name="Professional Networking Workshop",
        slug="professional-networking-workshop",
        category_slug="professional-development",
        description=(
            "Build confidence in establishing meaningful "
            "professional relationships. Practise introducing "
            "yourself, developing an elevator pitch, initiating "
            "professional conversations and maintaining "
            "connections with industry representatives."
        ),
        target_audience="Undergraduate and postgraduate students",
        delivery_format="hybrid",
        duration_minutes=90,
    ),

    ServiceSeed(
        name="Workplace Communication Skills",
        slug="workplace-communication-skills",
        category_slug="professional-development",
        description=(
            "Strengthen written and verbal communication skills "
            "for professional environments. Explore active "
            "listening, constructive feedback, workplace "
            "collaboration and effective communication "
            "across diverse teams."
        ),
        target_audience="Students preparing to enter the workforce",
        delivery_format="in_person",
        duration_minutes=120,
        price=Decimal("10.00"),
    ),

    # -----------------------------------------------------
    # Career Advising - Individual Career Guidance
    # -----------------------------------------------------

    ServiceSeed(
        name="One-to-One Career Advising",
        slug="one-to-one-career-advising",
        category_slug="individual-career-guidance",
        description=(
            "Receive individualized guidance on your career "
            "interests, academic background and professional "
            "aspirations. Explore suitable career pathways "
            "and identify practical steps towards your "
            "short-term and long-term objectives."
        ),
        target_audience="All students and recent graduates",
        delivery_format="hybrid",
        duration_minutes=45,
    ),

    ServiceSeed(
        name="Career Planning Session",
        slug="career-planning-session",
        category_slug="individual-career-guidance",
        description=(
            "Develop a structured career action plan based on "
            "your strengths, interests and professional goals. "
            "Identify relevant skills, development opportunities "
            "and achievable milestones for your transition "
            "from education to employment."
        ),
        target_audience="Students exploring career pathways",
        delivery_format="in_person",
        duration_minutes=60,
    ),

    # -----------------------------------------------------
    # Career Advising - Application Review
    # -----------------------------------------------------

    ServiceSeed(
        name="Individual CV Review",
        slug="individual-cv-review",
        category_slug="application-review",
        description=(
            "Receive personalized feedback on the structure, "
            "content and professional presentation of your CV. "
            "Identify opportunities to strengthen your "
            "achievement statements and tailor your experience "
            "to relevant employment applications."
        ),
        target_audience="Students and recent graduates",
        delivery_format="online",
        duration_minutes=30,
    ),

    ServiceSeed(
        name="Personal Mock Interview",
        slug="personal-mock-interview",
        category_slug="application-review",
        description=(
            "Participate in an individual simulated employment "
            "interview and receive constructive feedback on "
            "your responses, communication style and professional "
            "presentation. Identify specific improvements "
            "before attending an actual employer interview."
        ),
        target_audience="Students with upcoming employment interviews",
        delivery_format="in_person",
        duration_minutes=45,
    ),

    # -----------------------------------------------------
    # Career Advising - Further Studies and Internships
    # -----------------------------------------------------

    ServiceSeed(
        name="Graduate Studies Advising",
        slug="graduate-studies-advising",
        category_slug="further-studies-internships",
        description=(
            "Explore postgraduate study options in relation "
            "to your academic interests and career objectives. "
            "Receive guidance on programme selection, "
            "application preparation and the professional "
            "value of further education."
        ),
        target_audience="Final-year students and graduates",
        delivery_format="hybrid",
        duration_minutes=45,
    ),

    ServiceSeed(
        name="Internship Search Consultation",
        slug="internship-search-consultation",
        category_slug="further-studies-internships",
        description=(
            "Identify internship opportunities aligned with "
            "your academic discipline and professional "
            "interests. Develop an effective search strategy, "
            "prepare relevant applications and discuss "
            "expectations for workplace learning."
        ),
        target_audience="Undergraduate students seeking internships",
        delivery_format="online",
        duration_minutes=45,
    ),

    # -----------------------------------------------------
    # Employer Events - Recruitment Events
    # -----------------------------------------------------

    ServiceSeed(
        name="ACG Career Days",
        slug="acg-career-days",
        category_slug="recruitment-events",
        description=(
            "Explore employment and internship opportunities "
            "through engagement with employer representatives. "
            "Discover different organizations, learn about "
            "recruitment processes and develop connections "
            "with professionals across multiple industries."
        ),
        target_audience="Students and alumni",
        delivery_format="in_person",
        duration_minutes=360,
    ),

    ServiceSeed(
        name="Graduate Career Forum",
        slug="graduate-career-forum",
        category_slug="recruitment-events",
        description=(
            "Explore graduate employment pathways through "
            "career-focused discussions and employer "
            "presentations. Learn about entry-level roles, "
            "graduate recruitment programmes and the skills "
            "organizations seek in emerging professionals."
        ),
        target_audience="Final-year students and recent graduates",
        delivery_format="hybrid",
        duration_minutes=180,
    ),

    # -----------------------------------------------------
    # Employer Events - Employer Networking
    # -----------------------------------------------------

    ServiceSeed(
        name="Meet the Employers",
        slug="meet-the-employers",
        category_slug="employer-networking",
        description=(
            "Engage directly with employer representatives "
            "to explore organizational culture, professional "
            "expectations and potential career pathways. "
            "Practise networking and develop a better "
            "understanding of recruitment opportunities."
        ),
        target_audience="Students and recent graduates",
        delivery_format="in_person",
        duration_minutes=120,
    ),

    ServiceSeed(
        name="Industry Networking Session",
        slug="industry-networking-session",
        category_slug="employer-networking",
        description=(
            "Connect with professionals and peers from "
            "different industries in a structured networking "
            "environment. Exchange career insights, explore "
            "professional interests and develop meaningful "
            "industry relationships."
        ),
        target_audience="Students, graduates and alumni",
        delivery_format="in_person",
        duration_minutes=150,
        price=Decimal("20.00"),
    ),

    # -----------------------------------------------------
    # Employer Events - Industry Insights
    # -----------------------------------------------------

    ServiceSeed(
        name="Employer Company Presentation",
        slug="employer-company-presentation",
        category_slug="industry-insights",
        description=(
            "Gain insight into an employer's organizational "
            "structure, working environment and professional "
            "development opportunities. Explore recruitment "
            "expectations and learn about the competencies "
            "required for different career pathways."
        ),
        target_audience="Students exploring potential employers",
        delivery_format="online",
        duration_minutes=60,
    ),

    ServiceSeed(
        name="Industry Career Panel",
        slug="industry-career-panel",
        category_slug="industry-insights",
        description=(
            "Learn from industry professionals discussing "
            "career journeys, workplace challenges and emerging "
            "employment trends. Explore different professional "
            "pathways and gain practical insights into "
            "developing a successful career."
        ),
        target_audience="Undergraduate and postgraduate students",
        delivery_format="hybrid",
        duration_minutes=120,
    ),
)