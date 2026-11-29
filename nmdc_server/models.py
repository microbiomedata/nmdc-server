import enum
from datetime import UTC, datetime
from itertools import chain
from typing import Any, Dict, Iterator, List, Optional, Type, Union
from uuid import uuid4

from nmdc_schema.nmdc import SubmissionStatusEnum
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Table,
    Text,
    UniqueConstraint,
    column,
    event,
    func,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.ext.associationproxy import association_proxy
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import (  # type: ignore[attr-defined]
    Session,
    backref,
    column_property,
    declared_attr,
    deferred,
    query_expression,
    relationship,
)
from sqlalchemy.orm.attributes import get_history
from sqlalchemy.orm.relationships import RelationshipProperty

from nmdc_server.database import Base, update_multiomics_sql

# The models in the file are a specialized representation of the domain objects
# described by https://microbiomedata.github.io/nmdc-schema/.


def gold_url(base: str, id: str, gold_identifiers: Optional[list[str]] = None) -> Optional[str]:
    if id.startswith("gold:"):
        return f"{base}{id[5:]}"
    if gold_identifiers and gold_identifiers[0].lower().startswith("gold:"):
        return f"{base}{gold_identifiers[0][5:]}"
    return None


# Many tables have "inputs" and "outputs" attributes that are many-to-many
# relationships with a data_object.  These functions generate the sqlalchemy
# constructs for these relationships in a consistent way.
def input_association(table: str) -> Table:
    """Generate a many-to-many relationship with data_objects for inputs."""
    return Table(
        f"{table}_input_association",
        Base.metadata,
        Column(f"{table}_id", String, ForeignKey(f"{table}.id")),
        Column("data_object_id", String, ForeignKey("data_object.id")),
        UniqueConstraint(f"{table}_id", "data_object_id"),
    )


def input_relationship(association: Table) -> "RelationshipProperty[DataObject]":
    return relationship(
        "DataObject",
        secondary=association,
    )


def output_association(table: str) -> Table:
    """Generate a many-to-many relationship with data_objects for outputs."""
    return Table(
        f"{table}_output_association",
        Base.metadata,
        Column(f"{table}_id", String, ForeignKey(f"{table}.id")),
        Column("data_object_id", String, ForeignKey("data_object.id")),
        UniqueConstraint(f"{table}_id", "data_object_id"),
        Index(f"ix_{table}_output_dobj_id", "data_object_id"),
    )


def output_relationship(association: Table) -> "RelationshipProperty[DataObject]":
    return relationship(
        "DataObject",
        secondary=association,
    )


def informed_by_association(table: str) -> Table:
    """Generate a many-to-many relationship with omics_processing (DataGeneration)."""
    return Table(
        f"{table}_data_generation_association",
        Base.metadata,
        Column(f"{table}_id", String, ForeignKey(f"{table}.id")),
        Column("data_generation_id", String, ForeignKey("omics_processing.id")),
        UniqueConstraint(f"{table}_id", "data_generation_id"),
    )


def informed_by_relationship(association: Table) -> "RelationshipProperty[DataObject]":
    return relationship(
        "OmicsProcessing",
        secondary=association,
    )


# Store ENVO related data loaded from http://www.obofoundry.org/ontology/envo.html
class EnvoTerm(Base):
    __tablename__ = "envo_term"

    id = Column(String, primary_key=True)
    label = Column(String, nullable=False)
    data = Column(JSONB, nullable=False)

    # stubs don't yet know about "overlaps"
    ancestor_entities = relationship(  # type: ignore
        "EnvoTerm",
        primaryjoin="EnvoAncestor.id == EnvoTerm.id",
        secondary=lambda: EnvoAncestor.__table__,
        secondaryjoin="EnvoAncestor.ancestor_id == EnvoTerm.id",
        uselist=True,
        overlaps="parent_entities, id",
        viewonly=True,
    )
    parent_entities = relationship(  # type: ignore
        "EnvoTerm",
        primaryjoin="EnvoAncestor.id == EnvoTerm.id",
        secondary=lambda: EnvoAncestor.__table__,
        secondaryjoin="and_(EnvoAncestor.ancestor_id == EnvoTerm.id, EnvoAncestor.direct)",
        uselist=True,
        overlaps="ancestor_entities, id",
        viewonly=True,
    )

    ancestors = association_proxy("ancestor_entities", "label")
    parents = association_proxy("parent_entities", "label")

    @property
    def url(self) -> str:
        return f"http://purl.obolibrary.org/obo/{self.id}"


# This table stores denormalized envo hierarchy information so that we can
# query all ancestor terms with a recursive query.
class EnvoAncestor(Base):
    __tablename__ = "envo_ancestor"
    __table_args__ = (
        UniqueConstraint("id", "ancestor_id"),
        Index("idx_envo_ancestor_ancestor_id", "ancestor_id"),
    )

    id = Column(String, ForeignKey(EnvoTerm.id), nullable=False, primary_key=True)
    ancestor_id = Column(String, ForeignKey(EnvoTerm.id), nullable=False, primary_key=True)

    # denotes that the ancestor is a direct parent of the linked term
    direct = Column(Boolean, nullable=False, default=lambda: False)

    term = relationship(
        EnvoTerm,
        foreign_keys=[id],
        lazy="joined",
    )
    ancestor = relationship(EnvoTerm, foreign_keys=[ancestor_id], lazy="joined")


# Generic ontology models to store all ontology classes and relations
class OntologyClass(Base):
    __tablename__ = "ontology_class"

    id = Column(String, primary_key=True)  # e.g., "ENVO:00000001"
    type = Column(String, nullable=False, default="nmdc:OntologyClass")
    name = Column(String, nullable=False, index=True)  # label/name
    definition = Column(Text)
    alternative_names = Column(JSONB, default=list)  # array of strings
    is_root = Column(Boolean, nullable=False, default=False)
    is_obsolete = Column(Boolean, nullable=False, default=False)
    # Additional metadata can be stored in annotations
    annotations = Column(JSONB, default=dict)

    # Relationships where this class is the subject
    subject_relations = relationship(
        "OntologyRelation",
        foreign_keys="OntologyRelation.subject",
        back_populates="subject_class",
        cascade="all, delete-orphan",
    )

    # Relationships where this class is the object
    object_relations = relationship(
        "OntologyRelation",
        foreign_keys="OntologyRelation.object",
        back_populates="object_class",
        cascade="all, delete-orphan",
    )

    @property
    def ontology_prefix(self) -> str:
        """Extract the ontology prefix from the ID (e.g., 'ENVO' from 'ENVO:00000001')"""
        return self.id.split(":")[0] if ":" in self.id else ""


class OntologyRelation(Base):
    __tablename__ = "ontology_relation"
    __table_args__ = (
        UniqueConstraint(
            "subject", "predicate", "object", name="uq_ontology_relation_subject_predicate_object"
        ),
        Index("idx_ontology_relation_subject", "subject"),
        Index("idx_ontology_relation_object", "object"),
        Index("idx_ontology_relation_predicate", "predicate"),
    )

    id = Column(Integer, primary_key=True)
    subject = Column(String, ForeignKey(OntologyClass.id), nullable=False)
    predicate = Column(String, nullable=False)  # e.g., "rdfs:subClassOf", "BFO:0000050"
    object = Column(String, ForeignKey(OntologyClass.id), nullable=False)
    type = Column(String, nullable=False, default="nmdc:OntologyRelation")

    subject_class = relationship(
        "OntologyClass", foreign_keys=[subject], back_populates="subject_relations"
    )
    object_class = relationship(
        "OntologyClass", foreign_keys=[object], back_populates="object_relations"
    )


class KoTermToModule(Base):
    __tablename__ = "ko_term_to_module"

    term = Column(String, nullable=False, primary_key=True)
    module = Column(String, nullable=False, primary_key=True, index=True)


class KoTermToPathway(Base):
    __tablename__ = "ko_term_to_pathway"

    term = Column(String, nullable=False, primary_key=True)
    pathway = Column(String, nullable=False, primary_key=True, index=True)


class CogTermToPathway(Base):
    __tablename__ = "cog_term_to_pathway"

    term = Column(String, nullable=False, primary_key=True)
    pathway = Column(String, nullable=False, primary_key=True, index=True)


class CogTermToFunction(Base):
    __tablename__ = "cog_term_to_function"

    term = Column(String, nullable=False, primary_key=True)
    function = Column(String, nullable=False, primary_key=True, index=True)


class PfamEntryToClan(Base):
    __tablename__ = "pfam_entry_to_clan"

    entry = Column(String, nullable=False, primary_key=True)
    clan = Column(String, nullable=False, primary_key=True, index=True)


class GoTermToPfamEntry(Base):
    __tablename__ = "go_term_to_pfam_entry"

    term = Column(String, nullable=False, primary_key=True)
    entry = Column(String, nullable=False, primary_key=True, index=True)


class GoTermToKegg(Base):
    __tablename__ = "go_term_to_kegg_ortholog"

    term = Column(String, nullable=False, primary_key=True)
    kegg_term = Column(String, nullable=False, primary_key=True)


class KoTermText(Base):
    __tablename__ = "ko_term_text"

    term = Column(String, nullable=False, primary_key=True)
    text = Column(Text, nullable=False)


class PfamTermText(Base):
    __tablename__ = "pfam_term_text"

    term = Column(String, nullable=False, primary_key=True)
    text = Column(Text, nullable=False)


class CogTermText(Base):
    __tablename__ = "cog_term_text"

    term = Column(String, nullable=False, primary_key=True)
    text = Column(Text, nullable=False)


class GoTermText(Base):
    __tablename__ = "go_term_text"

    term = Column(String, nullable=False, primary_key=True)
    text = Column(Text, nullable=False)


class SearchIndex(Base):
    __tablename__ = "search_index"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)

    # Condition value (only == operator supported)
    table = Column(String, nullable=False)
    value = Column(String, nullable=False)
    field = Column(String, nullable=False)
    count = Column(Integer, nullable=False)


study_principal_investigator_association = Table(
    "study_principal_investigator_association",
    Base.metadata,
    Column("study_id", ForeignKey("study.id"), primary_key=True),
    Column(
        "principal_investigator_id",
        ForeignKey("principal_investigator.id"),
        primary_key=True,
    ),
)


class PrincipalInvestigator(Base):
    __tablename__ = "principal_investigator"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    name = Column(String, nullable=False)
    orcid = Column(String, nullable=True)

    # a PI profile image... originally we didn't have a place to store static content
    # so the image data is placed in the database.
    #
    # Note: We defer loading the actual image data until we actually need it. That way, we can
    #       determine whether it is present without waiting for all of its bytes to be transferred.
    #       Docs: https://docs.sqlalchemy.org/en/21/orm/mapping_api.html#sqlalchemy.orm.column_property
    #
    image = column_property(Column(LargeBinary, nullable=True), deferred=True)
    has_image = column_property(image.columns[0].isnot(None))

    @property
    def profile_image_url(self) -> Optional[str]:
        # If we've already attempted to load the image, itself, into memory, go ahead and use that
        # to determine whether an image exists. Otherwise, use the lighter-weight flag.
        if "image" in self.__dict__:
            has_img = self.__dict__["image"] is not None
        else:
            has_img = bool(self.has_image)

        if has_img:
            return f"/api/principal_investigator/{self.id}"
        return None

    studies = relationship(
        "Study",
        secondary=study_principal_investigator_association,
        back_populates="principal_investigators",
    )


class DOIType(enum.Enum):
    AWARD = "award_doi"
    DATASET = "dataset_doi"
    PUBLICATION = "publication_doi"


study_doi_association = Table(
    "study_doi_association",
    Base.metadata,
    Column("study_id", ForeignKey("study.id"), primary_key=True),
    Column("doi_id", ForeignKey("doi_info.id"), primary_key=True),
)


# Caches information from doi.org
class DOIInfo(Base):
    __tablename__ = "doi_info"

    id = Column(
        String,
        CheckConstraint(r"id ~* '^10.\d{4,9}/[-._;()/:a-zA-Z0-9]+$'", name="ck_doi_format"),
        primary_key=True,
    )
    info = Column(JSONB, nullable=False, default=dict)
    doi_type = Column(Enum(DOIType))
    studies = relationship("Study", secondary=study_doi_association, back_populates="dois")
    doi_provider = Column(String, nullable=True)


class AnnotatedModel:
    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)
    description = Column(String, nullable=False, default="")

    alternate_identifiers = Column(JSONB, nullable=False, default=list)
    annotations = Column(JSONB, nullable=False, default=dict)


# -- Updating Full Text Search (FTS) --
# To update the fields that are included and indexed for FTS, update the following:
# 1. The arguments in the `nmdc_study_fts` and `nmdc_biosample_fts` SQL functions defined in `database.py`.
# 2. The columns in the SELECT statements in the `nmdc_study_fts` and `nmdc_biosample_fts` SQL functions defined in `database.py`.
# 3. The columns included in the `__table_args__` Index definitions in the `Study` model below.
# 4. The columns included in the `__ts_vector__` assignment after the `Study` model definition below.
# 5. The columns included in the `__table_args__` Index definitions in the `Biosample` model below.
# 6. The columns included in the `__ts_vector__` assignment after the `Biosample` model definition below.
# 7. Update the Text Search section of the Data Portal User Guide documentation (https://github.com/microbiomedata/docs/blob/main/content/home/src/howto_guides/portal_guide.md#text-search).


class Study(Base, AnnotatedModel):
    __tablename__ = "study"

    # Study Index Creation (for FTS) Part 1:
    __table_args__ = (
        Index(
            "ix_study_fts",
            func.nmdc_study_fts(
                column("id"),
                column("name"),
                column("description"),
                column("gold_name"),
                column("gold_description"),
                column("scientific_objective"),
                column("annotations"),
                column("part_of"),
                column("children"),
            ),
            postgresql_using="gin",
        ),
    )

    add_date = Column(DateTime, nullable=True)
    mod_date = Column(DateTime, nullable=True)
    gold_name = Column(String, nullable=False, default="")
    gold_description = Column(String, nullable=False, default="")
    scientific_objective = Column(String, nullable=False, default="")
    dois = relationship("DOIInfo", secondary=study_doi_association, back_populates="studies")
    multiomics = Column(Integer, nullable=False, default=0)

    # TODO migrate these into relations or something
    has_credit_associations = Column(JSONB, nullable=True)
    protocol_link = Column(JSONB, nullable=True)
    funding_sources = Column(JSONB, nullable=True)
    gold_study_identifiers = Column(JSONB, nullable=True)

    study_category = Column(String, nullable=True)
    homepage_website = Column(JSONB, nullable=True)
    part_of = Column(JSONB, nullable=True)
    children = Column(JSONB, nullable=True)

    # These query expressions are a way to inject additional aggregation information
    # into the query at search time.  See `with_expression` usage in `query.py`.
    # TODO: Specify a default expression so that sample counts are present in
    #       non-search responses.
    sample_count = query_expression()
    omics_counts = query_expression()
    omics_processing_counts = query_expression()

    principal_investigators = relationship(
        "PrincipalInvestigator",
        secondary=study_principal_investigator_association,
        back_populates="studies",
    )
    # Keep the singular virtual attribute for backwards compatibility
    principal_investigator_name = association_proxy("principal_investigators", "name")
    #
    # Note: We defer loading the actual image data until we actually need it. That way, we can
    #       determine whether it is present without waiting for all of its bytes to be transferred.
    #       Docs: https://docs.sqlalchemy.org/en/21/orm/mapping_api.html#sqlalchemy.orm.column_property
    #
    image = column_property(Column(LargeBinary, nullable=True), deferred=True)
    has_image = column_property(image.columns[0].isnot(None))

    @property
    def image_url(self):
        # If we've already attempted to load the image, itself, into memory, go ahead and use that
        # to determine whether an image exists. Otherwise, use the lighter-weight flag.
        if "image" in self.__dict__:
            has_img = self.__dict__["image"] is not None
        else:
            has_img = bool(self.has_image)

        if has_img:
            return f"/api/study/{self.id}/image"
        return ""

    principal_investigator_websites = relationship("StudyWebsite", cascade="all", lazy="joined")

    @property
    def open_in_gold(self) -> Optional[str]:
        return gold_url(
            "https://gold.jgi.doe.gov/study?id=",
            self.id,
            self.gold_study_identifiers,  # type: ignore
        )

    @property
    def doi_map(self) -> Dict[str, Any]:
        doi_info = dict()
        for doi in self.dois:
            doi_info[doi.id] = {
                "info": doi.info,
                "category": doi.doi_type,
                "provider": doi.doi_provider,
            }
        return doi_info


# Study Index Creation (for FTS) Part 2:
Study.__ts_vector__ = func.nmdc_study_fts(
    Study.id,
    Study.name,
    Study.description,
    Study.gold_name,
    Study.gold_description,
    Study.scientific_objective,
    Study.annotations,
    Study.part_of,
    Study.children,
)

biosample_input_association = Table(
    "biosample_input_association",
    Base.metadata,
    Column("omics_processing_id", ForeignKey("omics_processing.id"), primary_key=True),
    Column("biosample_id", ForeignKey("biosample.id"), primary_key=True),
)


class Biosample(Base, AnnotatedModel):
    __tablename__ = "biosample"

    # Biosample Index Creation (for FTS) Part 1:
    __table_args__ = (
        Index(
            "ix_biosample_fts",
            func.nmdc_biosample_fts(
                column("id"),
                column("name"),
                column("description"),
                column("study_id"),
                column("env_broad_scale_id"),
                column("env_local_scale_id"),
                column("env_medium_id"),
                column("ecosystem"),
                column("ecosystem_category"),
                column("ecosystem_type"),
                column("ecosystem_subtype"),
                column("specific_ecosystem"),
                column("annotations"),
                column("alternate_identifiers"),
            ),
            postgresql_using="gin",
        ),
        Index("idx_biosample_env_broad_scale_id", "env_broad_scale_id"),
        Index("idx_biosample_env_local_scale_id", "env_local_scale_id"),
        Index("idx_biosample_env_medium_id", "env_medium_id"),
    )

    add_date = Column(DateTime, nullable=True)
    mod_date = Column(DateTime, nullable=True)
    collection_date = Column(DateTime, nullable=True)
    depth = Column(Float, nullable=True)
    env_broad_scale_id = Column(String, ForeignKey(EnvoTerm.id), nullable=True)
    env_local_scale_id = Column(String, ForeignKey(EnvoTerm.id), nullable=True)
    env_medium_id = Column(String, ForeignKey(EnvoTerm.id), nullable=True)

    # These columns can be null to accomodate legacy data, but all new data will have lat/lon
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)

    study_id = Column(String, ForeignKey("study.id"), nullable=False)
    multiomics = Column(Integer, nullable=False, default=0)
    badges = Column(JSONB, nullable=False, default=list, server_default="[]")
    emsl_biosample_identifiers = Column(JSONB, nullable=True)
    omics_processing = relationship(
        "OmicsProcessing",
        secondary=biosample_input_association,
        back_populates="biosample_inputs",
        cascade_backrefs=False,
    )

    # gold terms
    ecosystem = Column(String, nullable=True)
    ecosystem_category = Column(String, nullable=True)
    ecosystem_type = Column(String, nullable=True)
    ecosystem_subtype = Column(String, nullable=True)
    specific_ecosystem = Column(String, nullable=True)

    study = relationship(Study, backref=backref("biosamples", cascade_backrefs=False))
    env_broad_scale = relationship(EnvoTerm, foreign_keys=[env_broad_scale_id], lazy="joined")
    env_local_scale = relationship(EnvoTerm, foreign_keys=[env_local_scale_id], lazy="joined")
    env_medium = relationship(EnvoTerm, foreign_keys=[env_medium_id], lazy="joined")

    @property
    def env_broad_scale_terms(self) -> List[str]:
        return list(self.env_broad_scale.ancestors)

    @property
    def env_local_scale_terms(self) -> List[str]:
        return list(self.env_local_scale.ancestors)

    @property
    def env_medium_terms(self) -> List[str]:
        return list(self.env_medium.ancestors)

    @property
    def open_in_gold(self) -> Optional[str]:
        return gold_url("https://gold.jgi.doe.gov/biosample?id=", self.id)

    # Multiomics bit strings are denormalized information representing which
    # omics types exist for each sample.  This information is updated from a
    # sql query after ingestion.
    @classmethod
    def populate_multiomics(cls, db: Session):
        db.execute(update_multiomics_sql)
        db.commit()


# Biosample Index Creation (for FTS) Part 2:
Biosample.__ts_vector__ = func.nmdc_biosample_fts(
    Biosample.id,
    Biosample.name,
    Biosample.description,
    Biosample.study_id,
    Biosample.env_broad_scale_id,
    Biosample.env_local_scale_id,
    Biosample.env_medium_id,
    Biosample.ecosystem,
    Biosample.ecosystem_category,
    Biosample.ecosystem_type,
    Biosample.ecosystem_subtype,
    Biosample.specific_ecosystem,
    Biosample.annotations,
    Biosample.alternate_identifiers,
)


class BiosampleRelatedDocument(Base):
    """
    Table containing JSON documents (typically ingested from a MongoDB database)
    related to biosamples.
    """

    __tablename__ = "biosample_related_document"

    id = Column(String, primary_key=True, comment="The value in the document's 'id' field")
    biosample_ids = Column(
        ARRAY(String),
        nullable=False,
        default=list,
        comment="The IDs of all biosamples downstream of, upstream of, or representing the document",
    )
    high_level_type = Column(
        String,
        nullable=False,
        comment="High-level type of the document (e.g., 'nmdc:WorkflowExecution')",
    )
    document = Column(
        JSONB,
        nullable=False,
        comment="NMDC Schema-compliant document downstream of, upstream of, or representing the subject biosample",
    )
    downstream_neighbor_ids = Column(
        ARRAY(String),
        nullable=False,
        default=list,
        comment="IDs of documents that are immediately downstream of the document",
    )


Index(
    "ix_biosample_related_document_biosample_ids",
    BiosampleRelatedDocument.biosample_ids,
    postgresql_using="gin",
)
Index(
    "ix_biosample_related_document_high_level_type",
    BiosampleRelatedDocument.high_level_type,
)
Index(
    "ix_biosample_related_document_document_type",
    BiosampleRelatedDocument.document["type"].astext,
)
Index(
    "ix_biosample_related_document_downstream_neighbor_ids",
    BiosampleRelatedDocument.downstream_neighbor_ids,
    postgresql_using="gin",
)


omics_processing_output_association = output_association("omics_processing")


# This is a base class for all workflow processing activities.
# https://microbiomedata.github.io/nmdc-schema/WorkflowExecution/
# The term, "PipelineStep", is equivalent to "WorkflowExecution" in the NMDC schema.
class PipelineStep:
    __tablename__ = "base_pipeline_step"

    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)
    type = Column(String, nullable=False)
    git_url = Column(String, nullable=False)
    started_at_time = Column(DateTime, nullable=False)
    ended_at_time = Column(DateTime)
    execution_resource = Column(String, nullable=True)
    qc_status = Column(String, nullable=True)
    qc_comment = Column(String, nullable=True)
    has_failure_categorization = Column(JSONB, nullable=True)

    @declared_attr
    def superseded_by(cls):
        """
        Foreign key column referencing another record in the same table
        for which this record is superseded by.
        """
        return Column(String, ForeignKey(f"{cls.__tablename__}.id"), nullable=True)

    @declared_attr
    def supersedes(cls):
        """
        Foreign key column referencing another record in the same table
        for which this record supersedes (takes precedence over).
        """
        return relationship(cls.__name__, foreign_keys=f"[{cls.__name__}.superseded_by]")  # type: ignore[attr-defined]

    has_inputs = association_proxy("inputs", "id")
    has_outputs = association_proxy("outputs", "id")


READS_QC = "reads_qc"
reads_qc_input_association = input_association(READS_QC)
reads_qc_output_association = output_association(READS_QC)
reads_qc_data_generation_association = informed_by_association(READS_QC)


class ReadsQC(Base, PipelineStep):
    __tablename__ = READS_QC

    input_read_count = Column(BigInteger, nullable=True)
    input_read_bases = Column(BigInteger, nullable=True)
    output_read_count = Column(BigInteger, nullable=True)
    output_read_bases = Column(BigInteger, nullable=True)

    inputs = input_relationship(reads_qc_input_association)
    outputs = output_relationship(reads_qc_output_association)
    was_informed_by = informed_by_relationship(reads_qc_data_generation_association)


METAG_ASSEMBLY = "metagenome_assembly"
metagenome_assembly_input_association = input_association(METAG_ASSEMBLY)
metagenome_assembly_output_association = output_association(METAG_ASSEMBLY)
metagenome_assembly_data_generation_association = informed_by_association(METAG_ASSEMBLY)


class MetagenomeAssembly(Base, PipelineStep):
    __tablename__ = METAG_ASSEMBLY

    scaffolds = Column(Float, nullable=True)
    contigs = Column(Float, nullable=True)
    scaf_bp = Column(Float, nullable=True)
    contig_bp = Column(Float, nullable=True)
    scaf_n50 = Column(Float, nullable=True)
    scaf_l50 = Column(Float, nullable=True)
    ctg_n50 = Column(Float, nullable=True)
    ctg_l50 = Column(Float, nullable=True)
    scaf_n90 = Column(Float, nullable=True)
    scaf_l90 = Column(Float, nullable=True)
    ctg_n90 = Column(Float, nullable=True)
    ctg_l90 = Column(Float, nullable=True)
    scaf_max = Column(Float, nullable=True)
    ctg_max = Column(Float, nullable=True)
    scaf_n_gt50k = Column(Float, nullable=True)
    scaf_l_gt50k = Column(Float, nullable=True)
    scaf_pct_gt50k = Column(Float, nullable=True)
    num_input_reads = Column(Float, nullable=True)
    num_aligned_reads = Column(Float, nullable=True)

    scaf_logsum = Column(Float, nullable=True)
    scaf_powsum = Column(Float, nullable=True)
    ctg_logsum = Column(Float, nullable=True)
    ctg_powsum = Column(Float, nullable=True)
    asm_score = Column(Float, nullable=True)
    gap_pct = Column(Float, nullable=True)
    gc_avg = Column(Float, nullable=True)
    gc_std = Column(Float, nullable=True)

    inputs = input_relationship(metagenome_assembly_input_association)
    outputs = output_relationship(metagenome_assembly_output_association)
    was_informed_by = informed_by_relationship(metagenome_assembly_data_generation_association)


METAT_ASSEMBLY = "metatranscriptome_assembly"
metatranscriptome_assembly_input_association = input_association(METAT_ASSEMBLY)
metatranscriptome_assembly_output_association = output_association(METAT_ASSEMBLY)
metatranscriptome_assembly_data_generation_association = informed_by_association(METAT_ASSEMBLY)


class MetatranscriptomeAssembly(Base, PipelineStep):
    __tablename__ = METAT_ASSEMBLY

    scaffolds = Column(Float, nullable=True)
    contigs = Column(Float, nullable=True)
    scaf_bp = Column(Float, nullable=True)
    contig_bp = Column(Float, nullable=True)
    scaf_n50 = Column(Float, nullable=True)
    scaf_l50 = Column(Float, nullable=True)
    ctg_n50 = Column(Float, nullable=True)
    ctg_l50 = Column(Float, nullable=True)
    scaf_n90 = Column(Float, nullable=True)
    scaf_l90 = Column(Float, nullable=True)
    ctg_n90 = Column(Float, nullable=True)
    ctg_l90 = Column(Float, nullable=True)
    scaf_max = Column(Float, nullable=True)
    ctg_max = Column(Float, nullable=True)
    scaf_n_gt50k = Column(Float, nullable=True)
    scaf_l_gt50k = Column(Float, nullable=True)
    scaf_pct_gt50k = Column(Float, nullable=True)
    num_input_reads = Column(Float, nullable=True)
    num_aligned_reads = Column(Float, nullable=True)

    scaf_logsum = Column(Float, nullable=True)
    scaf_powsum = Column(Float, nullable=True)
    ctg_logsum = Column(Float, nullable=True)
    ctg_powsum = Column(Float, nullable=True)
    asm_score = Column(Float, nullable=True)
    gap_pct = Column(Float, nullable=True)
    gc_avg = Column(Float, nullable=True)
    gc_std = Column(Float, nullable=True)

    inputs = input_relationship(metatranscriptome_assembly_input_association)
    outputs = output_relationship(metatranscriptome_assembly_output_association)
    was_informed_by = informed_by_relationship(
        metatranscriptome_assembly_data_generation_association
    )


METAG_ANNOTATION = "metagenome_annotation"
metagenome_annotation_input_association = input_association(METAG_ANNOTATION)
metagenome_annotation_output_association = output_association(METAG_ANNOTATION)
metagenome_annotation_data_generation_association = informed_by_association(METAG_ANNOTATION)


class MetagenomeAnnotation(Base, PipelineStep):
    __tablename__ = METAG_ANNOTATION

    inputs = input_relationship(metagenome_annotation_input_association)
    outputs = output_relationship(metagenome_annotation_output_association)
    was_informed_by = informed_by_relationship(metagenome_annotation_data_generation_association)


METAT_ANNOTATION = "metatranscriptome_annotation"
metatranscriptome_annotation_input_association = input_association(METAT_ANNOTATION)
metatranscriptome_annotation_output_association = output_association(METAT_ANNOTATION)
metatranscriptome_annotation_data_generation_association = informed_by_association(METAT_ANNOTATION)


class MetatranscriptomeAnnotation(Base, PipelineStep):
    __tablename__ = METAT_ANNOTATION

    inputs = input_relationship(metatranscriptome_annotation_input_association)
    outputs = output_relationship(metatranscriptome_annotation_output_association)
    was_informed_by = informed_by_relationship(
        metatranscriptome_annotation_data_generation_association
    )


METAP_ANALYSIS = "metaproteomic_analysis"
metaproteomic_analysis_input_association = input_association(METAP_ANALYSIS)
metaproteomic_analysis_output_association = output_association(METAP_ANALYSIS)
metaproteomic_analysis_data_generation_association = informed_by_association(METAP_ANALYSIS)


class MetaproteomicAnalysis(Base, PipelineStep):
    __tablename__ = METAP_ANALYSIS

    metaproteomics_analysis_category = Column(String, nullable=False, default="")

    inputs = input_relationship(metaproteomic_analysis_input_association)
    outputs = output_relationship(metaproteomic_analysis_output_association)
    was_informed_by = informed_by_relationship(metaproteomic_analysis_data_generation_association)


MAGS_ANALYSIS = "mags_analysis"
mags_analysis_input_association = input_association(MAGS_ANALYSIS)
mags_analysis_output_association = output_association(MAGS_ANALYSIS)
mags_analysis_data_generation_association = informed_by_association(MAGS_ANALYSIS)


class MAGsAnalysis(Base, PipelineStep):
    __tablename__ = MAGS_ANALYSIS

    input_contig_num = Column(BigInteger)
    too_short_contig_num = Column(BigInteger)
    low_depth_contig_num = Column(BigInteger)
    unbinned_contig_num = Column(BigInteger)
    binned_contig_num = Column(BigInteger)

    inputs = input_relationship(mags_analysis_input_association)
    outputs = output_relationship(mags_analysis_output_association)
    was_informed_by = informed_by_relationship(mags_analysis_data_generation_association)


class MAG(Base):
    __tablename__ = "mag"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    mags_analysis_id = Column(String, ForeignKey("mags_analysis.id"), nullable=False)
    bin_name = Column(String, nullable=True)
    number_of_contig = Column(BigInteger, nullable=True)
    completeness = Column(Float, nullable=True)
    contamination = Column(Float, nullable=True)
    gene_count = Column(BigInteger, nullable=True)
    bin_quality = Column(String, nullable=True)
    num_16s = Column(BigInteger, nullable=True)
    num_5s = Column(BigInteger, nullable=True)
    num_23s = Column(BigInteger, nullable=True)
    num_t_rna = Column(BigInteger, nullable=True)

    mags_analysis = relationship(MAGsAnalysis, backref="mags_list")


NOM_ANALYSIS = "nom_analysis"
nom_analysis_input_association = input_association(NOM_ANALYSIS)
nom_analysis_output_association = output_association(NOM_ANALYSIS)
nom_analysis_data_generation_association = informed_by_association(NOM_ANALYSIS)


class NOMAnalysis(Base, PipelineStep):
    __tablename__ = NOM_ANALYSIS

    inputs = input_relationship(nom_analysis_input_association)
    outputs = output_relationship(nom_analysis_output_association)
    was_informed_by = informed_by_relationship(nom_analysis_data_generation_association)


READ_BASED_ANALYSIS = "read_based_analysis"
read_based_analysis_input_association = input_association(READ_BASED_ANALYSIS)
read_based_analysis_output_association = output_association(READ_BASED_ANALYSIS)
read_based_analysis_data_generation_association = informed_by_association(READ_BASED_ANALYSIS)


class ReadBasedAnalysis(Base, PipelineStep):
    __tablename__ = READ_BASED_ANALYSIS

    inputs = input_relationship(read_based_analysis_input_association)
    outputs = output_relationship(read_based_analysis_output_association)
    was_informed_by = informed_by_relationship(read_based_analysis_data_generation_association)


METAT = "metatranscriptome"
metatranscriptome_input_association = input_association(METAT)
metatranscriptome_output_association = output_association(METAT)
metatranscriptome_data_generation_association = informed_by_association(METAT)


class Metatranscriptome(Base, PipelineStep):
    """Corresponds to the metatranscriptome_expression_analysis_set"""

    __tablename__ = METAT

    inputs = input_relationship(metatranscriptome_input_association)
    outputs = output_relationship(metatranscriptome_output_association)
    was_informed_by = informed_by_relationship(metatranscriptome_data_generation_association)


METAB_ANALYSIS = "metabolomics_analysis"
metabolomics_analysis_input_association = input_association(METAB_ANALYSIS)
metabolomics_analysis_output_association = output_association(METAB_ANALYSIS)
metabolomics_analysis_data_generation_association = informed_by_association(METAB_ANALYSIS)


class MetabolomicsAnalysis(Base, PipelineStep):
    __tablename__ = METAB_ANALYSIS

    inputs = input_relationship(metabolomics_analysis_input_association)
    outputs = output_relationship(metabolomics_analysis_output_association)
    was_informed_by = informed_by_relationship(metabolomics_analysis_data_generation_association)


# The term, "OmicsProcessing", has been updated to the term, "DataGeneration""
class OmicsProcessing(Base, AnnotatedModel):
    __tablename__ = "omics_processing"

    _exclude_superseded: bool = False
    """Optionally set to True to exclude superseded workflow executions from the `omics_data` property."""

    add_date = Column(DateTime, nullable=True)
    mod_date = Column(DateTime, nullable=True)

    biosample_inputs = relationship(
        "Biosample",
        secondary=biosample_input_association,
        back_populates="omics_processing",
        cascade_backrefs=False,
    )
    study_id = Column(String, ForeignKey("study.id"), nullable=True)
    study = relationship("Study", backref=backref("omics_processing", cascade_backrefs=False))

    outputs = output_relationship(omics_processing_output_association)
    has_outputs = association_proxy("outputs", "id")

    # This will either be the ID of a manifest_set document of type
    # poolable_replicates, or the ID of the data_generation_set document.
    # Used to inform the "true" counts of data_generation (omics_processing)
    # records.
    poolable_replicates_manifest_id = Column(String, nullable=True)

    @property
    def open_in_gold(self) -> Optional[str]:
        return gold_url("https://gold.jgi.doe.gov/project?id=", self.id)

    reads_qc = relationship(
        "ReadsQC", secondary=reads_qc_data_generation_association, back_populates="was_informed_by"
    )
    metatranscriptome_annotation = relationship(
        "MetatranscriptomeAnnotation",
        secondary=metatranscriptome_annotation_data_generation_association,
        back_populates="was_informed_by",
    )
    metaproteomic_analysis = relationship(
        "MetaproteomicAnalysis",
        secondary=metaproteomic_analysis_data_generation_association,
        back_populates="was_informed_by",
    )
    mags_analysis = relationship(
        "MAGsAnalysis",
        secondary=mags_analysis_data_generation_association,
        back_populates="was_informed_by",
    )
    read_based_analysis = relationship(
        "ReadBasedAnalysis",
        secondary=read_based_analysis_data_generation_association,
        back_populates="was_informed_by",
    )
    nom_analysis = relationship(
        "NOMAnalysis",
        secondary=nom_analysis_data_generation_association,
        back_populates="was_informed_by",
    )
    metabolomics_analysis = relationship(
        "MetabolomicsAnalysis",
        secondary=metabolomics_analysis_data_generation_association,
        back_populates="was_informed_by",
    )
    metatranscriptome = relationship(
        "Metatranscriptome",
        secondary=metatranscriptome_data_generation_association,
        back_populates="was_informed_by",
    )
    metagenome_assembly = relationship(
        "MetagenomeAssembly",
        secondary=metagenome_assembly_data_generation_association,
        back_populates="was_informed_by",
    )
    metatranscriptome_assembly = relationship(
        "MetatranscriptomeAssembly",
        secondary=metatranscriptome_assembly_data_generation_association,
        back_populates="was_informed_by",
    )
    metagenome_annotation = relationship(
        "MetagenomeAnnotation",
        secondary=metagenome_annotation_data_generation_association,
        back_populates="was_informed_by",
    )

    # This property injects information in the omics_processing result
    # regarding output data from workflow processing runs. Because there
    # are no filters that filter out individual processing runs, this
    # can be done outside of the main query. For this reason, it does
    # not have to be added as a `query_expression`.
    @property
    def omics_data(self) -> Iterator["PipelineStep"]:
        all_items: list["PipelineStep"] = list(
            chain(
                self.reads_qc,
                self.metatranscriptome_annotation,
                self.metaproteomic_analysis,
                self.mags_analysis,
                self.read_based_analysis,
                self.nom_analysis,
                self.metabolomics_analysis,
                self.metatranscriptome,
                self.metagenome_assembly,
                self.metatranscriptome_assembly,
                self.metagenome_annotation,
            )
        )
        # Sort by type first, then by ended_at_time descending (newer first).
        # Items without an ended_at_time are sorted last within their type.
        all_items.sort(
            key=lambda item: (
                item.type,
                item.ended_at_time is None,
                -(item.ended_at_time.timestamp() if item.ended_at_time else 0),
            )
        )
        # If the `_exclude_superseded` attribute is set to True,
        # filter out any items that have been superseded by another item.
        # This happens when the `include_superseded_workflow_executions` parameter
        # in the search_biosample query is set to False.
        if self._exclude_superseded:
            return (item for item in all_items if not item.superseded_by)
        return iter(all_items)


class DataObject(Base):
    __tablename__ = "data_object"

    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)
    description = Column(String, nullable=False, default="")
    file_size_bytes = Column(BigInteger, nullable=True)
    md5_checksum = Column(String, nullable=True)
    url = Column(String, nullable=True)
    file_type = Column(String, nullable=True)
    file_type_description = Column(String, nullable=True)

    # denormalized relationship with a workflow activity output
    workflow_type = Column(String, nullable=True)

    # denormalized relationship representing the source omics_processing
    # TODO: investigate whether or not these can be removed completely in
    # favor of the association table omics_processing_output_association
    omics_processing_id = Column(String, ForeignKey("omics_processing.id"), nullable=True)
    omics_processing = relationship(OmicsProcessing)

    # Note that we're telling mypy to ignore this weird typing.
    # We are declaring this as a list of OmicsProcessing (which it is),
    # but mypy expects a RelationshipValue. This might be avoidable in
    # SQLAlchemy 2.0 using Mapped[...]
    omics_processings: List[OmicsProcessing] = relationship(
        OmicsProcessing,
        secondary=omics_processing_output_association,
        back_populates="outputs",
    )  # type: ignore

    # Define a property that can be used to shortcut calculating counts.
    # Useful when downstream code can more efficiently determine download
    # counts for a batch of DataObjects and inject those counts.
    _download_count: Optional[int] = None

    @hybrid_property
    def downloads(self) -> int:
        # TODO: This can probably be done with a more efficient aggregation
        if self._download_count is None:
            return len(self.download_entities) + len(self.bulk_download_entities)
        return self._download_count


class Website(Base):
    __tablename__ = "website"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    url = Column(String, nullable=False, unique=True)


class StudyWebsite(Base):
    __tablename__ = "study_website"

    study_id = Column(String, ForeignKey("study.id"), primary_key=True)
    website_id = Column(UUID(as_uuid=True), ForeignKey("website.id"), primary_key=True)

    website = relationship(Website, cascade="all")


# This table contains KO terms detected in metagenome and metaproteomic workflow
# activities
class GeneFunction(Base):
    __tablename__ = "gene_function"

    id = Column(String, primary_key=True)


# Store references to individual downloads to provide download statistics information.
class FileDownload(Base):
    __tablename__ = "file_download"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    created = Column(DateTime, nullable=False, default=lambda: datetime.now(UTC))
    data_object_id = Column(String, ForeignKey("data_object.id"), nullable=False, index=True)
    ip = Column(String, nullable=False)
    user_agent = Column(String, nullable=True)
    orcid = Column(String, nullable=False)

    data_object = relationship(DataObject, backref="download_entities")


# This is a basic mutex lock to ensure only 1 ingest job is queued at a time.
class IngestLock(Base):
    __tablename__ = "ingest_lock"
    __table_args__ = (CheckConstraint("id", name="singleton"),)

    id = Column(Boolean, primary_key=True, default=True)
    started = Column(DateTime, nullable=False, default=lambda: datetime.now(UTC))


ModelType = Union[
    Type[Study],
    Type[OmicsProcessing],
    Type[DataObject],
    Type[Biosample],
    Type[ReadsQC],
    Type[MetagenomeAssembly],
    Type[MetatranscriptomeAssembly],
    Type[MetagenomeAnnotation],
    Type[MetatranscriptomeAnnotation],
    Type[MetaproteomicAnalysis],
    Type[MAGsAnalysis],
    Type[ReadBasedAnalysis],
    Type[NOMAnalysis],
    Type[MetabolomicsAnalysis],
    Type[Metatranscriptome],
    Type[GeneFunction],
    Type[Base],
]

workflow_activity_types = [
    ReadsQC,
    MetagenomeAssembly,
    MetatranscriptomeAssembly,
    MetagenomeAnnotation,
    MetatranscriptomeAnnotation,
    MetaproteomicAnalysis,
    MAGsAnalysis,
    ReadBasedAnalysis,
    NOMAnalysis,
    MetabolomicsAnalysis,
    Metatranscriptome,
]
workflow_activity_to_data_generation_map = {
    ReadsQC.__tablename__: reads_qc_data_generation_association,
    MetagenomeAssembly.__tablename__: metagenome_assembly_data_generation_association,
    MetatranscriptomeAssembly.__tablename__: metatranscriptome_assembly_data_generation_association,
    MetagenomeAnnotation.__tablename__: metagenome_annotation_data_generation_association,
    MetatranscriptomeAnnotation.__tablename__: metatranscriptome_annotation_data_generation_association,  # noqa
    MetaproteomicAnalysis.__tablename__: metaproteomic_analysis_data_generation_association,
    MAGsAnalysis.__tablename__: mags_analysis_data_generation_association,
    ReadBasedAnalysis.__tablename__: read_based_analysis_data_generation_association,
    NOMAnalysis.__tablename__: nom_analysis_data_generation_association,
    MetabolomicsAnalysis.__tablename__: metabolomics_analysis_data_generation_association,
    Metatranscriptome.__tablename__: metatranscriptome_data_generation_association,
}


# denormalized tables
# These tables store aggregated gene function annotation data. The aggregations
# are generated in mongo and these tables are built during the ingeset of the
# associated pipelines
class MGAGeneFunctionAggregation(Base):
    __tablename__ = "mga_gene_function_aggregation"

    metagenome_annotation_id = Column(String, ForeignKey(MetagenomeAnnotation.id), primary_key=True)
    gene_function_id = Column(String, ForeignKey(GeneFunction.id), primary_key=True)
    count = Column(BigInteger, nullable=False)


class MetaPGeneFunctionAggregation(Base):
    __tablename__ = "metap_gene_function_aggregation"

    metaproteomic_analysis_id = Column(
        String, ForeignKey("metaproteomic_analysis.id"), primary_key=True
    )
    gene_function_id = Column(String, ForeignKey(GeneFunction.id), primary_key=True)
    count = Column(BigInteger, nullable=False)


class MetaTGeneFunctionAggregation(Base):
    __tablename__ = "metat_gene_function_aggregation"

    metatranscriptome_annotation_id = Column(
        String, ForeignKey(MetatranscriptomeAnnotation.id), primary_key=True
    )
    gene_function_id = Column(String, ForeignKey(GeneFunction.id), primary_key=True)
    count = Column(BigInteger, nullable=False)


# Used to store a reference to a user requested zip download.  This is stored
# in a table primarily to avoid a large query string in the zip download GET
# endpoint. Since the GET endpoint cannot be protected by Bearer token auth,
# these rows are marked as expired after the first download. In the future,
# we could also expire these rows after a certain amount of time.
class BulkDownload(Base):
    __tablename__ = "bulk_download"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    created = Column(DateTime, nullable=False, default=lambda: datetime.now(UTC))

    # information about the requestor (as in the FileDownload table)
    orcid = Column(String, nullable=False)
    ip = Column(String, nullable=False)
    user_agent = Column(String, nullable=True)

    # the list of conditions on the biosample query `List[ConditionSchema]`
    conditions = Column(JSONB, nullable=False)

    # the filter on data objects `List[DataObjectFilter]`
    filter = Column(JSONB, nullable=True)

    # Whether or not to include data objects from older workflow executions
    # (ones that have been superseded) in the bulk download
    include_superseded_workflow_executions = Column(Boolean, nullable=False, default=False)

    expired = Column(Boolean, nullable=False, default=False)

    rocrate_metadata_cache = Column(
        JSONB,
        nullable=True,
        comment=(
            "Temporary RO-Crate metadata cache populated when a bulk download is created and "
            "cleared after ZipStreamer retrieves it"
        ),
    )


class BulkDownloadDataObject(Base):
    __tablename__ = "bulk_download_data_object"

    bulk_download_id = Column(UUID(as_uuid=True), ForeignKey(BulkDownload.id), primary_key=True)
    data_object_id = Column(String, ForeignKey(DataObject.id), primary_key=True)

    # the path inside the zip file
    path = Column(String, nullable=False)

    bulk_download = relationship(
        BulkDownload,
        backref=backref("files", lazy="select", cascade="all", cascade_backrefs=False),
    )
    data_object = relationship(
        DataObject,
        lazy="joined",
        cascade="save-update,delete",
        backref=backref("bulk_download_entities", cascade_backrefs=False),
    )


Index("bulk_download_data_object_id_idx", BulkDownloadDataObject.data_object_id)


class EnvoTree(Base):
    __tablename__ = "envo_tree"

    # Surrogate primary key to allow multiple parents per term
    pk = Column(Integer, primary_key=True)
    # The ontology term ID (e.g., "ENVO:00000447", "PO:0009005")
    id = Column(String, nullable=False)
    # Parent term ID, NULL for root nodes
    parent_id = Column(String, index=True)


class User(Base):
    __tablename__ = "user_logins"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    orcid = Column(String, nullable=False)
    name = Column(String)
    email = Column(String, nullable=True)
    is_admin = Column(Boolean, nullable=False, default=False)


class SubmissionEditorRole(str, enum.Enum):
    editor = "editor"
    owner = "owner"
    viewer = "viewer"
    metadata_contributor = "metadata_contributor"
    reviewer = "reviewer"


class SubmissionSourceClient(str, enum.Enum):
    submission_portal = "submission_portal"
    field_notes = "field_notes"
    nmdc_edge = "nmdc_edge"


class SubmissionImagesObject(Base):
    """References to objects stored in the Google Cloud Storage `nmdc-submission-images` bucket.

    The primary key of this table is called `name` because it corresponds to the object name in
    the bucket.

    See also:
        - https://cloud.google.com/storage/docs/objects
    """

    __tablename__ = "submission_images_object"

    name = Column(String, primary_key=True)
    size = Column(BigInteger, nullable=False, comment="Size of the file in bytes")
    content_type = Column(String, nullable=False)


"""Association table to link submissions and study-level images"""
submission_study_image_association = Table(
    "submission_study_image_association",
    Base.metadata,
    Column("submission_metadata_id", ForeignKey("submission_metadata.id"), primary_key=True),
    Column(
        "submission_images_object_name",
        ForeignKey("submission_images_object.name"),
        primary_key=True,
    ),
)

# TODO: It would be nice if this could be derived from the schema
ENVIRONMENTAL_DATA_SLOTS = [
    "air_data",
    "built_env_data",
    "host_associated_data",
    "hcr_cores_data",
    "hcr_fluids_swabs_data",
    "biofilm_data",
    "misc_envs_data",
    "plant_associated_data",
    "sediment_data",
    "soil_data",
    "wastewater_sludge_data",
    "water_data",
]


class SubmissionMetadata(Base):
    __tablename__ = "submission_metadata"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    author_orcid = Column(String, nullable=False)
    created = Column(DateTime, nullable=False, default=lambda: datetime.now(UTC))
    study_form = Column(JSONB, nullable=True)
    author_id = Column(UUID(as_uuid=True), ForeignKey(User.id))
    study_name = Column(String, nullable=True)
    field_notes_metadata = Column(JSONB, nullable=True)
    is_test_submission = Column(Boolean, nullable=False, default=False)
    nmdc_study_id = Column(String, nullable=True)
    date_last_modified = Column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    github_issue = Column(String, nullable=True)

    # The client which initially created the submission. A null value indicates it was created by
    # an "unregistered" client. This could be legitimate usage, but it should be monitored.
    source_client = Column(Enum(SubmissionSourceClient), nullable=True)

    author = relationship(
        "User", foreign_keys=[author_id], primaryjoin="SubmissionMetadata.author_id == User.id"
    )

    # Power the lock/unlock mechanism
    locked_by_id = Column(UUID(as_uuid=True), ForeignKey(User.id))
    locked_by = relationship(
        "User",
        foreign_keys=[locked_by_id],
        primaryjoin="SubmissionMetadata.locked_by_id == User.id",
    )
    lock_updated = Column(DateTime, nullable=True, default=lambda: datetime.now(UTC))

    # Roles
    roles = relationship("SubmissionRole", back_populates="submission", cascade_backrefs=False)

    # Images
    pi_image_name = Column(String, ForeignKey(SubmissionImagesObject.name), nullable=True)
    pi_image = relationship(
        "SubmissionImagesObject",
        foreign_keys=[pi_image_name],
        primaryjoin="SubmissionMetadata.pi_image_name == SubmissionImagesObject.name",
        cascade="all, delete-orphan",
        single_parent=True,
    )
    primary_study_image_name = Column(
        String, ForeignKey(SubmissionImagesObject.name), nullable=True
    )
    primary_study_image = relationship(
        "SubmissionImagesObject",
        foreign_keys=[primary_study_image_name],
        primaryjoin="SubmissionMetadata.primary_study_image_name == SubmissionImagesObject.name",
        cascade="all, delete-orphan",
        single_parent=True,
    )
    study_images = relationship(
        SubmissionImagesObject, secondary=submission_study_image_association
    )
    sample_sets = relationship(
        "SubmissionSampleSet", cascade="all, delete-orphan", cascade_backrefs=False
    )

    @property
    def editors(self) -> list[str]:
        return [role.user_orcid for role in self.roles if role.role == SubmissionEditorRole.editor]

    @property
    def viewers(self) -> list[str]:
        return [role.user_orcid for role in self.roles if role.role == SubmissionEditorRole.viewer]

    @property
    def metadata_contributors(self) -> list[str]:
        return [
            role.user_orcid
            for role in self.roles
            if role.role == SubmissionEditorRole.metadata_contributor
        ]

    @property
    def reviewers(self) -> list[str]:
        return [
            role.user_orcid for role in self.roles if role.role == SubmissionEditorRole.reviewer
        ]

    @property
    def owners(self) -> list[str]:
        return [role.user_orcid for role in self.roles if role.role == SubmissionEditorRole.owner]

    @property
    def contributors(self) -> list[str]:
        contributor_roles = [
            SubmissionEditorRole.owner,
            SubmissionEditorRole.editor,
            SubmissionEditorRole.metadata_contributor,
        ]
        return [role.user_orcid for role in self.roles if role.role in contributor_roles]

    @property
    def study_images_total_size(self) -> int:
        """Calculate the total size (in bytes) of all study images associated with this
        submission."""
        return sum(image.size for image in self.study_images) if self.study_images else 0

    @property
    def sample_count(self) -> int:
        if not self.sample_sets:
            return 0

        return sum(sample_set.sample_count for sample_set in self.sample_sets)


class SubmissionSampleSet(Base):
    __tablename__ = "submission_sample_set"

    id = Column(type_=UUID(as_uuid=True), primary_key=True, default=uuid4)
    submission_metadata_id = Column(
        UUID(as_uuid=True), ForeignKey(SubmissionMetadata.id), nullable=False
    )
    name = Column(String, nullable=False)
    created = Column(DateTime, nullable=False, default=lambda: datetime.now(UTC))
    date_last_modified = Column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    status = Column(String, nullable=False, default=SubmissionStatusEnum.InProgress.text)
    github_issue = Column(String, nullable=True)
    templates = Column(JSONB, nullable=False)
    sample_environment_form = Column(JSONB, nullable=False)
    sender_shipping_info_form = Column(JSONB, nullable=False)
    multi_omics_form = Column(JSONB, nullable=False)
    sample_data = Column(JSONB, nullable=False)
    submission_metadata = relationship("SubmissionMetadata", viewonly=True)

    # EMSL LIMS export bookkeeping. Populated by the
    # send-to-LIMS endpoint: per-sample results (entity_id / error) plus the timestamp of the
    # most recent export attempt. See nmdc_server/emsl/lims_export.py.
    lims_export_results = Column(JSONB, nullable=True)
    lims_exported_at = Column(DateTime, nullable=True)

    @property
    def sample_count(self) -> int:
        if not isinstance(self.sample_data, dict):
            return 0

        sample_data = self.sample_data.get("data", {})
        if not sample_data:
            return 0

        count = 0
        for slot in sample_data:
            if slot in ENVIRONMENTAL_DATA_SLOTS:
                samples = sample_data.get(slot, [])
                count += len(samples)
        return count


class SubmissionRole(Base):
    __tablename__ = "submission_role"
    __table_args__ = (UniqueConstraint("submission_id", "user_orcid"),)

    submission_id = Column(UUID(as_uuid=True), ForeignKey(SubmissionMetadata.id), primary_key=True)
    # Use a plain string column over FK to support adding permissions for people who
    # haven't yet signed into the Data Portal
    user_orcid = Column(String, primary_key=True)
    role = Column(Enum(SubmissionEditorRole))

    submission = relationship("SubmissionMetadata", back_populates="roles", cascade_backrefs=False)


class AuthorizationCode(Base):
    __tablename__ = "authorization_code"

    code = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey(User.id), nullable=False)
    created = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    redirect_uri = Column(String, nullable=False)
    exchanged = Column(Boolean, nullable=False, default=False)

    user = relationship(
        "User", foreign_keys=[user_id], primaryjoin="AuthorizationCode.user_id == User.id"
    )


class InvalidatedToken(Base):
    __tablename__ = "invalidated_token"

    token = Column(String, primary_key=True)


# ORM event listener to conditionally update date_last_modified only when submission data changes
@event.listens_for(SubmissionMetadata, "before_update")
def update_submission_metadata_date(mapper, _connection, target):
    """
    Update date_last_modified only when actual submission data changes, not when lock-related fields are modified.

    This event fires before an UPDATE statement is executed. We check which attributes have changed
    and only set date_last_modified to the current time if submission data columns changed.
    """

    # Columns that relate to the lock mechanism and should not trigger a date_last_modified update
    lock_columns = {"locked_by_id", "locked_by", "lock_updated"}

    # Check if any submission data column has been modified
    for col in mapper.columns:
        if col.name not in lock_columns:
            history = get_history(target, col.name)
            # If this column has been changed (has_changes returns True when value differs from DB)
            if history.has_changes():
                target.date_last_modified = datetime.now(UTC)
                return


SUBMISSION_SAMPLE_SET_MUTABLE_COLUMNS = {
    "name",
    "status",
    "templates",
    "sample_environment_form",
    "sender_shipping_info_form",
    "multi_omics_form",
    "sample_data",
}


@event.listens_for(Session, "before_flush")
def update_submission_sample_set_timestamps(session: Session, _flush_context, _instances) -> None:
    """Keep sample set and parent submission timestamps in sync before flush."""
    now = datetime.now(UTC)

    for obj in session.new.union(session.dirty):
        if not isinstance(obj, SubmissionSampleSet):
            continue

        is_new = obj in session.new
        # The "new" incoming sample set already has a date_last_modified timestamp. This is an
        # expected scenario during ingest where existing sample sets are copied from one database
        # to the other. Do not update the sample set or parent submission timestamps in this case.
        if is_new and obj.date_last_modified is not None:
            continue

        if not is_new and not any(
            get_history(obj, column_name).has_changes()
            for column_name in SUBMISSION_SAMPLE_SET_MUTABLE_COLUMNS
        ):
            continue

        obj.date_last_modified = now
        session.execute(
            update(SubmissionMetadata.__table__)
            .where(SubmissionMetadata.id == obj.submission_metadata_id)
            .values(date_last_modified=now)
        )
