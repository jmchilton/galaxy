"""Put the rerun of a job in the place of that job."""

import json
import logging

from galaxy.exceptions import (
    AuthenticationRequired,
    RequestParameterInvalidException,
)
from galaxy.job_execution.actions.post import ActionBox
from galaxy.managers.context import ProvidesHistoryContext
from galaxy.model import (
    DatasetCollection,
    HistoryDatasetAssociation,
    Job,
    WorkflowRequestInputParameter,
)
from galaxy.tools.job_parameters import is_element_identifier_parameter
from galaxy.tools.parameters import update_dataset_ids

log = logging.getLogger(__name__)

# The output datasets of the old job with the outputs of the rerun that replace them.
ReplacementsT = dict[HistoryDatasetAssociation, HistoryDatasetAssociation]


def remap_job_on_rerun(trans: ProvidesHistoryContext, rerun_remap_job_id: int, current_job: Job) -> None:
    """
    Put a job in the place of the job it is a rerun of (because that one failed initially).

    If a job fails, the user has the option to try the job again with changed parameters. Jobs that wait for the
    outputs of the old job are resumed with the outputs of the rerun instead, and the output collections and the
    workflow run of the old job follow the rerun.

    This changes many objects that belong together, so it leaves the commit to the caller.
    """
    old_job = _get_job_to_replace(trans, rerun_remap_job_id, current_job)
    # Need to flush here so that referencing outputs by id works
    trans.sa_session.flush()
    _copy_actions_and_identifiers(trans, old_job, current_job)
    # The jobs can have different outputs, if the settings of one filter them out or if the old job discovered some.
    old_outputs = {jtod.name: jtod.dataset for jtod in old_job.output_datasets}
    replacements = {
        old_outputs[jtod.name]: jtod.dataset for jtod in current_job.output_datasets if jtod.name in old_outputs
    }
    _resume_dependent_jobs(current_job, replacements)
    # Before the output collections, because from then on the rerun's own ones can't be told from those of the old job.
    _take_over_places_in_history(old_job, current_job, replacements)
    _take_over_output_collections(old_job, current_job, replacements)
    _take_over_workflow_step(old_job, current_job, replacements)


def _get_job_to_replace(trans: ProvidesHistoryContext, rerun_remap_job_id: int, current_job: Job) -> Job:
    old_job = trans.sa_session.get(Job, rerun_remap_job_id)
    if not old_job:
        # I don't think that can really happen
        raise RequestParameterInvalidException("rerun_remap_job_id parameter is invalid")
    old_tool = trans.app.toolbox.get_tool(old_job.tool_id, exact=False)
    new_tool = trans.app.toolbox.get_tool(current_job.tool_id, exact=False)
    if old_tool and new_tool and old_tool.old_id != new_tool.old_id:
        # If we currently only have the old or new tool installed we'll find the other tool anyway with `exact=False`.
        # If we don't have the tool at all we'll fail anyway, no need to worry here.
        raise RequestParameterInvalidException(
            f"Old tool id ({old_job.tool_id}) does not match rerun tool id ({current_job.tool_id})"
        )
    if current_job.user_id is None and current_job.session_id is None:
        raise AuthenticationRequired("Authentication required to remap job dependencies")
    if not old_job.is_owned_by(current_job.user_id, current_job.session_id):
        raise RequestParameterInvalidException("Cannot remap job dependencies for job not created by current user.")
    return old_job


def _copy_actions_and_identifiers(trans: ProvidesHistoryContext, old_job: Job, current_job: Job) -> None:
    # Duplicate PJAs before remap.
    for pjaa in old_job.post_job_actions:
        current_job.add_post_job_action(pjaa.post_job_action)
    if invocation_step := old_job.workflow_invocation_step:
        replacement_dict = {
            parameter.name: parameter.value
            for parameter in invocation_step.workflow_invocation.input_parameters
            if parameter.type == WorkflowRequestInputParameter.types.REPLACEMENT_PARAMETERS
        }
        for pja in invocation_step.workflow_step.post_job_actions:
            # execute immediate actions here, with workflow context.
            if pja.action_type in ActionBox.immediate_actions:
                ActionBox.execute(trans.app, trans.sa_session, pja, current_job, replacement_dict)
    for p in old_job.parameters:
        if is_element_identifier_parameter(p.name):
            current_job.parameters.append(p.copy())


def _resume_dependent_jobs(current_job: Job, replacements: ReplacementsT) -> None:
    for old_output, new_output in replacements.items():
        # Each association leaves the relationship as its dataset is changed, so go through a copy.
        for jtid in list(old_output.dependent_jobs):
            dependent_job = jtid.job
            if not dependent_job.is_owned_by(current_job.user_id, current_job.session_id):
                continue
            input_values = {p.name: json.loads(p.value) for p in dependent_job.parameters if p.value is not None}
            input_values = update_dataset_ids(input_values, {old_output.id: new_output.id}, src="hda")
            for p in dependent_job.parameters:
                if p.name in input_values:
                    p.value = json.dumps(input_values[p.name])
            jtid.dataset = new_output
            dependent_job.resume(flush=False)
            log.info(f"Job {dependent_job.id} input HDA {old_output.id} remapped to new HDA {new_output.id}")


def _take_over_places_in_history(old_job: Job, current_job: Job, replacements: ReplacementsT) -> None:
    """Show the outputs of the rerun instead of the old ones, except for those that the user finds in a collection."""
    old_collections = {
        (jtodc.name, jtodc.dataset_collection_instance.history_id)
        for jtodc in old_job.output_dataset_collection_instances
    }
    # The collection of a mapped over job lacks a dataset that only the rerun makes, so that one stays visible.
    additional_datasets = {jtod.name for jtod in current_job.output_datasets} - {
        jtod.name for jtod in old_job.output_datasets
    }
    for output_association in current_job.output_datasets + current_job.output_dataset_collection_instances:
        name = output_association.name
        if name not in additional_datasets and (name, output_association.item.history_id) in old_collections:
            output_association.item.visible = False
    if current_job.history_id == old_job.history_id:
        for old_output, new_output in replacements.items():
            new_output.hid = old_output.hid
        for jtod in old_job.output_datasets:
            jtod.dataset.visible = False


def _take_over_output_collections(old_job: Job, current_job: Job, replacements: ReplacementsT) -> None:
    new_collections = {
        jtodc.name: jtodc.dataset_collection_instance.collection
        for jtodc in current_job.output_dataset_collection_instances
    }
    # Each association leaves the relationship as its job is changed, so go through a copy.
    for jtodc in list(old_job.output_dataset_collection_instances):
        hdca = jtodc.dataset_collection_instance
        old_collection = hdca.collection
        # The collections of a mapped over step belong to all of its jobs, see _take_over_workflow_step.
        if hdca.job == old_job:
            new_collection = new_collections.get(jtodc.name)
            if not new_collection:
                # The settings of the rerun filter this output out.
                continue
            hdca.job = current_job
            if not _has_same_elements(old_collection, new_collection, replacements):
                hdca.collection = new_collection
        jtodc.job = current_job
        # Other jobs can wait for elements of the old collection, so also do this if it isn't used here anymore.
        old_collection.replace_failed_elements(replacements)
        hdca.update()
    for jtoidca in old_job.output_dataset_collections:
        jtoidca.dataset_collection.replace_failed_elements(replacements)


def _has_same_elements(
    old_collection: DatasetCollection, new_collection: DatasetCollection, replacements: ReplacementsT
) -> bool:
    """
    Whether the old collection is like that of the rerun, once its datasets are replaced.

    That isn't so if the jobs discover the elements, which a rerun only does once it's done, or if the collection is
    structured like an input and the rerun has another one.
    """
    new_hda_ids = {old_output.id: new_output.id for old_output, new_output in replacements.items()}
    elements = [
        (identifiers, new_hda_ids.get(hda_id)) for identifiers, hda_id in old_collection.element_identifiers_and_hda_ids
    ]
    return bool(elements) and elements == new_collection.element_identifiers_and_hda_ids


def _take_over_workflow_step(old_job: Job, current_job: Job, replacements: ReplacementsT) -> None:
    """Make the step of a workflow run, or a tool run mapped over a collection, refer to the rerun."""
    if implicit_collection_jobs_association := old_job.implicit_collection_jobs_association:
        # If the rerun is itself mapped over, it later gets an association of its own. Setting `job` here would let
        # that one clear this one.
        implicit_collection_jobs_association.job_id = current_job.id
    if invocation_step := old_job.workflow_invocation_step:
        invocation_step.job = current_job
        invocation_step.workflow_invocation.replace_datasets(replacements)
